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


PLAFOND_IMAGES = 7 * 1024 * 1024


def _mime(image):
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    raise ValueError("Image PNG ou JPEG attendue.")


@dataclass(frozen=True)
class ImagesMCP:
    informations: dict
    images: tuple[bytes, ...]

    @classmethod
    def paginer(cls, informations, pages, debut, total):
        """Pages (légende, octets) à partir de debut. Compter le base64 et les deux copies du résumé."""
        import json

        if type(debut) is not int or not 0 <= debut < total:
            raise ValueError("Début hors des images disponibles.")
        images, legendes = [], []
        taille = 0
        for legende, image in pages:
            _mime(image)
            suivant = debut + len(images) + 1
            infos = dict(informations, images=[*legendes, legende], debut=debut, total=total,
                         debut_suivant=suivant if suivant < total else None)
            resume = json.dumps(infos, ensure_ascii=False)
            # Enveloppe JSON-RPC, id, environnement et métadonnées des blocs.
            taille += 4 * ((len(image) + 2) // 3) + 100
            if taille + len(resume.encode()) + len(json.dumps(resume, ensure_ascii=False).encode()) + 4096 > PLAFOND_IMAGES:
                break
            images.append(image)
            legendes.append(legende)
            retenu = infos
            if suivant == total:
                break
        if not images:
            raise ValueError("Image absente ou trop volumineuse.")
        return cls(retenu, tuple(images))

    def blocs(self):
        return [{"type": "image", "mimeType": _mime(image), "data": base64.b64encode(image).decode("ascii")}
                for image in self.images]
