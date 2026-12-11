# Décisions d'architecture (ADR)

Chaque décision structurante est consignée ici : contexte, décision, conséquences, et ce qui la ferait revoir. Un ADR n'est pas réécrit (un fait qui a changé depuis s'ajoute à la fin, daté) : s'il est remplacé, un nouvel ADR le dit et l'ancien passe au statut « remplacé ».

| N° | Décision | Statut |
|---|---|---|
| [0001](0001-acces-anonyme.md) | Accès anonyme seulement | accepté |
| [0002](0002-quotas-90-pour-cent.md) | Espacement dérivé des quotas publiés, 90 % par défaut | accepté |
| [0003](0003-reponse-brute-et-identite.md) | La réponse reçue d'abord ; identité contrôlée, jamais supposée | accepté |
| [0004](0004-couches-par-contrats.md) | Couches imposées par contrats plutôt que réorganisation en sous-paquets | accepté |
| [0005](0005-dataclasses-sans-pydantic.md) | Dataclasses figées, sans pydantic | accepté |
| [0006](0006-sortie-cli.md) | Une enveloppe JSON par appel de la CLI | accepté |
| [0007](0007-etat-partage-du-limiteur.md) | L'état du limiteur dans un backend : mémoire, fichier SQLite ou Redis | accepté |
| [0008](0008-stockage-du-corpus.md) | Stockage du corpus : arborescence lisible, journal et index, sans blobs ni migration | accepté |
