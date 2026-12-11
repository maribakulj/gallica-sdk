# 0007 — L'état du limiteur dans un backend : mémoire, fichier SQLite ou Redis

Statut : accepté.

## Contexte

Les quotas sont comptés par adresse IP (ADR 0002). Un limiteur en mémoire ne voit que son processus : dix scripts lancés en parallèle, ou plusieurs machines derrière une même adresse publique, dépassent le quota sans le savoir. L'audit relevait que rien n'empêchait ce cas, sinon une consigne dans la documentation.

## Décision

- `RateLimiter` décide *quand* une requête part ; un backend (`gallica.limiting`) garde l'état que tous les clients partagent : prochain créneau libre par compartiment, pause demandée par la passerelle et son époque (qui invalide les créneaux réservés avant elle), octets d'images de la dernière minute.
- Trois backends, de même contrat :
  - **mémoire** (défaut) : les fils d'un processus, sans dépendance ;
  - **SQLite** : les processus d'une machine, par un fichier verrouillé à chaque opération (`BEGIN IMMEDIATE`), bibliothèque standard seulement ;
  - **Redis** (extra `redis`) : plusieurs machines, chaque opération étant un script Lua atomique daté par l'horloge du serveur.
- Chaque opération est atomique ; l'admission se décide au départ de la requête, pas à la réservation (une pause survenue pendant l'attente impose une nouvelle réservation).
- Le SDK ne choisit pas le partage à la place de l'utilisateur : le défaut reste la mémoire, sans fichier ni serveur implicites.

## Conséquences

- Les mêmes propriétés (espacement par compartiment et global, aucune requête admise pendant une pause, aucun créneau dans une pause, budget d'octets sur une fenêtre glissante) sont vérifiées sur les trois backends par une seule suite (`tests/test_limiter_backends.py`), avec horloge contrôlée ; des processus réels partagent un fichier SQLite, et un serveur Redis dans le job `redis-backend`.
- SQLite exige un disque local et un backend ouvert dans chaque processus (pas d'héritage par `fork`).
- Redis ajoute une dépendance optionnelle et un serveur à exploiter ; les clés portent une étiquette de hachage commune pour tenir sur un nœud de Redis Cluster.

## Ce qui ferait revoir la décision

Une passerelle qui exposerait elle-même le crédit restant (en-têtes de quota), qui permettrait de se régler sur elle plutôt que de compter côté client ; ou un besoin de partage sans serveur entre machines.

## Mise à jour (11 décembre 2026)

Exception au dernier point de la décision : la ligne de commande, dont chaque appel est un processus, partage par défaut son espacement dans un fichier SQLite de l'utilisateur (`GALLICA_LIMITER=off` pour ne rien partager). L'API Python garde la mémoire.
