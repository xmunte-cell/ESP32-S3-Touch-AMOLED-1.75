"""
title: Jarvis Confirma
author: Jarvis
version: 0.2.0
description: Quan l'usuari diu "sí" a una proposta [CONFIRMA id], crea l'esdeveniment a n8n directament, sense dependre que el model cridi l'eina.
"""

import re
import unicodedata

import requests
from pydantic import BaseModel, Field

SI = ("si", "sii", "d acord", "confirma", "confirmo", "endavant", "vale", "val", "ok", "okay",
      "correcte", "perfecte", "fes ho", "crea ho", "apunta ho", "es clar", "clar", "yes")
NO = ("no", "cancel", "deixa ho", "millor no", "espera")


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # format amb parts (text, imatges...)
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def _normalitza(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def _comenca(w: str, paraules) -> bool:
    return any(w == p or w.startswith(p + " ") or (p.endswith(("cancel",)) and w.startswith(p))
               for p in paraules)


class Filter:
    class Valves(BaseModel):
        N8N_URL: str = Field(
            default="http://192.168.128.249:5678/webhook/jarvis-agenda",
            description="La mateixa adreça que a l'eina Jarvis Agenda.",
        )
        N8N_TOKEN: str = Field(default="", description="El mateix token que a l'eina Jarvis Agenda.")
        TIMEOUT: int = Field(default=15)

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __user__: dict = None, __event_emitter__=None) -> dict:
        msgs = body.get("messages") or []
        if len(msgs) < 2 or msgs[-1].get("role") != "user":
            return body
        anterior = next((m for m in reversed(msgs[:-1]) if m.get("role") == "assistant"), None)
        if not anterior:
            return body
        text_anterior = _text(anterior.get("content"))
        ids = re.findall(r"CONFIRMA\W{0,3}([A-Za-z0-9]{4,10})\b", text_anterior)
        # Sense etiqueta però amb una pregunta de confirmació: n8n agafa la proposta pendent més recent.
        if not ids and not re.search(r"confirm", text_anterior, re.I):
            return body
        ident = ids[-1].lower() if ids else ""
        original = _text(msgs[-1].get("content"))
        # La placa hi afegeix una nota entre parèntesis: aquí ja no cal.
        paraules = re.sub(r"\s*\((Confirmat|No el cre).*\)\s*$", "", original, flags=re.S).strip()
        w = _normalitza(paraules)

        if _comenca(w, NO):
            nota = "(L'usuari NO vol crear l'esdeveniment. No el creïs i no cridis cap eina; digues que d'acord.)"
        elif _comenca(w, SI):
            if __event_emitter__:
                await __event_emitter__({"type": "status", "data": {"description": "Creant l'esdeveniment a l'agenda...", "done": False}})
            resultat = self._confirma(ident)
            if __event_emitter__:
                ok = '"ok":true' in resultat.replace(" ", "")
                await __event_emitter__({"type": "status", "data": {"description": "Esdeveniment creat" if ok else "No s'ha pogut crear l'esdeveniment", "done": True}})
            nota = (
                f"(Ja s'ha intentat crear l'esdeveniment proposat. Resultat del calendari: {resultat} "
                "Explica-ho a l'usuari en una frase. Si el resultat diu ok true, digues que ja és a l'agenda; "
                "si diu error, explica l'error. No cridis cap eina.)"
            )
        else:
            return body
        msgs[-1]["content"] = f"{paraules}\n\n{nota}"
        return body

    def _confirma(self, ident: str) -> str:
        if not self.valves.N8N_TOKEN:
            return '{"ok": false, "error": "Falta el N8N_TOKEN a les Valves del filtre Jarvis Confirma."}'
        try:
            r = requests.post(
                self.valves.N8N_URL,
                json={"accio": "confirma", "id": ident},
                headers={"X-Jarvis-Token": self.valves.N8N_TOKEN},
                timeout=self.valves.TIMEOUT,
            )
            return r.text if r.status_code == 200 else f'{{"ok": false, "error": "n8n ha respost {r.status_code}"}}'
        except requests.RequestException as e:
            return f'{{"ok": false, "error": "no puc connectar amb n8n ({e.__class__.__name__})"}}'
