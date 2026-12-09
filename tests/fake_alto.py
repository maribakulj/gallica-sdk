"""Smallest valid ALTO page for offline tests (BnF production namespace)."""

from __future__ import annotations


def alto(view: int = 1, number: str | None = None) -> bytes:
    """Return an ALTO page for ``view``; ``number`` is the numeric part of the ARK."""
    identifier = f' ID="alto.{number}"' if number else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<alto xmlns="http://bibnum.bnf.fr/ns/alto_prod"{identifier}>'
        "<Description><MeasurementUnit>pixel</MeasurementUnit>"
        f"<sourceImageInformation><fileName>{view:08d}.tif</fileName></sourceImageInformation>"
        "</Description>"
        f'<Layout><Page ID="PAG_{view:08d}" WIDTH="1000" HEIGHT="1500"><PrintSpace>'
        '<TextBlock ID="TB1" HPOS="10" VPOS="10" WIDTH="100" HEIGHT="20"><TextLine ID="TL1">'
        '<String ID="S1" CONTENT="mot" HPOS="10" VPOS="10" WIDTH="40" HEIGHT="20" WC="0.9"/>'
        "</TextLine></TextBlock></PrintSpace></Page></Layout></alto>"
    ).encode()
