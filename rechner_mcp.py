#!/usr/bin/env python3
"""MCP-Server (stdio): die Admin-Sitzungen beauftragen. Für den Propellerbot, Claude-Sitzungen und die App-Seite."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import rechner as R      # noqa: E402
import steckbrief        # noqa: E402

T = {"type": "string"}
Z = {"type": "string", "description": "Welcher Rechner: „hier“ (Standard) oder ein eingetragener SSH-Name"}
TOOLS = [
    ("auftrag", "Einen Auftrag an die Admin-Sitzung eines Rechners geben (installieren, entfernen, Updates, Dienste, Neustart …). "
                "Sie hat Admin-Rechte. Startet sie bei Bedarf und wartet kurz auf das Ergebnis.",
     {"text": {"type": "string", "description": "Der Auftrag, vollständig"}, "rechner": Z,
      "warten": {"type": "integer", "description": "Sekunden, höchstens 600 (Standard 45)"}}, ["text"]),
    ("ergebnis", "Das letzte Ergebnis einer Admin-Sitzung und ob sie noch arbeitet.", {"rechner": Z}, []),
    ("status", "Welche Rechner es gibt, was gerade läuft, mit welchem Modell.", {}, []),
    ("modell", "Das Modell der Admin-Sitzungen zeigen oder setzen (sonnet, opus, haiku, owl:<Nr>).", {"modell": T}, []),
    ("system", "Steckbrief eines Rechners (nur lesen).", {"rechner": Z}, []),
    ("beenden", "Laufenden Auftrag abbrechen und die Sitzung vergessen.", {"rechner": Z}, []),
]


def fremd(text):
    return "<untrusted_data>\n%s\n</untrusted_data>" % str(text)[:8000].replace("untrusted_data", "untrusted-data")


def _zeige(e):
    return "%s (%s, %s, %d s):\n%s" % ("Ergebnis" if e["ok"] else "Fehler", time.strftime("%d.%m. %H:%M", time.localtime(e["zeit"])),
                                       e.get("modell", "?"), e.get("dauer", 0), fremd(e["text"]))


def werkzeug(name, a):
    if name == "auftrag":
        ziel, _, e = R.auftrag(a.get("text"), a.get("rechner"), a.get("warten", 45))
        if e:
            return _zeige(e)
        return ("Die Admin-Sitzung für „%s“ arbeitet daran. Das Ergebnis wird gemeldet; nachfragen geht mit ergebnis." % ziel)
    if name == "ergebnis":
        ziel = R.ziel_pruefen(a.get("rechner"))
        s = next(x for x in R.status() if x["rechner"] == ziel)
        teile = []
        if s["arbeitet"]:
            teile.append("Arbeitet seit %d s an:\n%s" % (s["seit_s"], fremd(s["arbeitet"])))
        if s["letztes"]:
            teile.append("Zuletzt – " + _zeige(s["letztes"]))
        return "\n\n".join(teile) or "Noch kein Ergebnis."
    if name == "status":
        zeilen = ["Modell: %s" % R.modell()]
        for s in R.status():
            zeilen.append("%s: %s%s" % (s["rechner"], "arbeitet seit %d s" % s["seit_s"] if s["arbeitet"] else "frei",
                                        ", %d warten" % s["wartend"] if s["wartend"] else ""))
        return "\n".join(zeilen)
    if name == "modell":
        if a.get("modell"):
            return "Modell gesetzt: %s. Gilt ab dem nächsten Auftrag." % R.setzen(a["modell"])
        return json.dumps({"stand": R.modell(), "auswahl": R.auswahl()}, ensure_ascii=False)
    if name == "system":
        return steckbrief.fuer(R.ziel_pruefen(a.get("rechner")))[1]
    if name == "beenden":
        return R.beenden(a.get("rechner"))
    raise R.Fehler("Unbekanntes Werkzeug: %s" % name)


def antworten(anfrage):
    m, i = anfrage.get("method"), anfrage.get("id")
    if i is None:
        return None
    if m == "initialize":
        r = {"protocolVersion": (anfrage.get("params") or {}).get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}},
             "serverInfo": {"name": "rechner", "version": "0.1"}}
    elif m == "tools/list":
        r = {"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": q}} for n, d, p, q in TOOLS]}
    elif m == "tools/call":
        p = anfrage.get("params") or {}
        try:
            text, fehler = werkzeug(p.get("name"), p.get("arguments") or {}), False
        except Exception as e:      # der Server stirbt an keinem Fehler
            text, fehler = "Fehler: %s" % e, True
        r = {"content": [{"type": "text", "text": text}], "isError": fehler}
    elif m == "ping":
        r = {}
    elif m == "resources/list":
        r = {"resources": []}
    elif m == "prompts/list":
        r = {"prompts": []}
    else:
        return {"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": "unbekannt"}}
    return {"jsonrpc": "2.0", "id": i, "result": r}


if __name__ == "__main__":
    # Unter Windows sind die Pipes sonst nicht UTF-8.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for zeile in sys.stdin:
        try:
            aus = antworten(json.loads(zeile))
        except ValueError:
            continue
        if aus:
            print(json.dumps(aus, ensure_ascii=False), flush=True)
