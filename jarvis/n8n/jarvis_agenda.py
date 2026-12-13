"""
title: Jarvis Agenda
author: Jarvis
version: 0.3.0
description: Consulta i crea esdeveniments al Google Calendar a través d'n8n, sempre amb confirmació.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from pydantic import BaseModel, Field


class Tools:
    class Valves(BaseModel):
        N8N_URL: str = Field(
            default="http://192.168.128.249:5678/webhook/jarvis-agenda",
            description="Adreça de producció del webhook d'n8n (no la de test).",
        )
        N8N_TOKEN: str = Field(
            default="",
            description="El mateix valor que la credencial 'Jarvis token' (capçalera X-Jarvis-Token) d'n8n.",
        )
        TIMEOUT: int = Field(default=15, description="Segons d'espera màxims.")

    def __init__(self):
        self.valves = self.Valves()

    def _avui(self) -> str:
        dies = ["dilluns", "dimarts", "dimecres", "dijous", "divendres", "dissabte", "diumenge"]
        ara = datetime.now(ZoneInfo("Europe/Madrid"))
        return f"{dies[ara.weekday()]} {ara.strftime('%Y-%m-%d')}, {ara.strftime('%H:%M')}"

    def _data_passada(self, data: str) -> str:
        """Retorna un error si la data (AAAA-MM-DD) ja ha passat; si no, cadena buida."""
        try:
            d = datetime.strptime(data, "%Y-%m-%d").date()
        except ValueError:
            return f"Error: la data ha de ser AAAA-MM-DD. Avui és {self._avui()}."
        if d < datetime.now(ZoneInfo("Europe/Madrid")).date():
            return (
                f"Error: {data} ja ha passat. Avui és {self._avui()}. "
                "Torna a calcular la data amb l'any correcte i torna a cridar la funció."
            )
        return ""

    def _crida(self, cos: dict) -> str:
        if not self.valves.N8N_TOKEN:
            return "Error: falta configurar N8N_TOKEN a les Valves de l'eina."
        try:
            r = requests.post(
                self.valves.N8N_URL,
                json=cos,
                headers={"X-Jarvis-Token": self.valves.N8N_TOKEN},
                timeout=self.valves.TIMEOUT,
            )
        except requests.RequestException as e:
            return f"Error: no puc connectar amb n8n ({e.__class__.__name__})."
        if r.status_code != 200:
            return f"Error: n8n ha respost {r.status_code}."
        return r.text

    def consulta_agenda(self, des_de: str, fins_a: str) -> str:
        """
        Retorna els esdeveniments de l'agenda de l'usuari entre dues dates, totes dues incloses.
        Fes-la servir per a qualsevol pregunta sobre l'agenda, per exemple "què tinc demà?".
        Calcula les dates a partir de la data d'avui del missatge de sistema (any actual).
        :param des_de: primer dia, en format AAAA-MM-DD
        :param fins_a: últim dia, en format AAAA-MM-DD (com a molt 31 dies després de des_de)
        """
        return self._crida({"accio": "consulta", "des_de": des_de, "fins_a": fins_a})

    def proposa_esdeveniment(
        self, titol: str, data: str, hora: str, durada_min: int = 60
    ) -> str:
        """
        Prepara un esdeveniment nou però NO el crea. Retorna un id i un resum.
        Després llegeix el resum a l'usuari, pregunta si el confirma i acaba la resposta
        exactament amb [CONFIRMA id], posant-hi l'id retornat (per exemple [CONFIRMA k3x9qa]).
        Calcula la data a partir de la data d'avui del missatge de sistema (any actual, mai un any passat).
        No inventis el títol, el dia ni l'hora: si en falta algun, pregunta-ho abans de cridar aquesta funció.
        :param titol: títol curt de l'esdeveniment (màxim 60 caràcters)
        :param data: dia, en format AAAA-MM-DD
        :param hora: hora d'inici, en format HH:MM de 24 hores
        :param durada_min: durada en minuts; si l'usuari no la diu, 60
        """
        error = self._data_passada(data)
        if error:
            return error
        return self._crida(
            {
                "accio": "proposa",
                "titol": titol,
                "data": data,
                "hora": hora,
                "durada_min": durada_min,
            }
        )

    def confirma_esdeveniment(self, id: str) -> str:
        """
        Crea de veritat l'esdeveniment proposat abans amb proposa_esdeveniment.
        Crida-la sempre que l'assistent hagi acabat el missatge anterior amb [CONFIRMA id] i l'usuari
        respongui que sí ("sí", "d'acord", "endavant", "confirma", "perfecte", "vale").
        Si diu que no, o parla d'una altra cosa, no la cridis.
        :param id: l'id que va retornar proposa_esdeveniment (el que surt a [CONFIRMA id])
        """
        return self._crida({"accio": "confirma", "id": id})
