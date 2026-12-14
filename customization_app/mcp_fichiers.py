"""Résultat typé pour transmettre un fichier MCP sans le sérialiser en texte."""
from __future__ import annotations

import base64
from dataclasses import dataclass


@dataclass(frozen=True)
class FichierMCP:
    contenu: bytes
    nom: str
    uri: str
    mime_type: str
    informations: dict

    def blocs(self):
        return [{"type": "resource", "resource": {
            "uri": self.uri, "mimeType": self.mime_type,
            "blob": base64.b64encode(self.contenu).decode("ascii"),
            "_meta": {"aquaworld/filename": self.nom},
        }, "annotations": {"audience": ["user"]}}]
