from pathlib import Path

URI = "ui://aquaworld/articles-session-v1.html"
MIME = "text/html;profile=mcp-app"


def resources():
    from .service import enabled
    return [{"uri": URI, "name": "Session Articles", "mimeType": MIME}] if enabled() else []


def read(uri):
    if uri != URI or not resources():
        raise ValueError("Ressource inconnue.")
    return {"contents": [{"uri": URI, "mimeType": MIME,
                          "text": Path(__file__).with_name("session_widget.html").read_text(),
                          "_meta": {"ui": {"prefersBorder": True, "csp": {"connectDomains": [], "resourceDomains": []}}}}]}


def decorate(outils):
    for outil in outils:
        if outil["name"] == "voir_session_articles":
            outil["_meta"] = {"ui": {"resourceUri": URI}}
    return outils
