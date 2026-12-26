#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kirjanpito.py — kevyt, pankkiriippumaton henkilökohtainen rahaputki.

Ei riippuvuuksia (pelkkä Pythonin standardikirjasto). Idempotentti:
saman tiliotteen voi tuoda montaa kertaa, päällekkäisyydet ohitetaan.

Komennot:
  python3 kirjanpito.py aja                # lue inbox/, luokittele, raportoi
  python3 kirjanpito.py opi               # lue täytetty tarkistettavat.csv takaisin
  python3 kirjanpito.py raportti [--kk N] # rakenna raportit uudelleen
  python3 kirjanpito.py budjetti-ehdotus  # ehdota raamit toteuman mediaanista
  python3 kirjanpito.py kurkista TIEDOSTO # näytä miten tiedosto tulkittaisiin
  python3 kirjanpito.py pankkihaku        # ohjattu käyttöönotto: automaattinen pankkihaku
  python3 kirjanpito.py netto [--kuiva]   # netto-omaisuuden snapshot Google Sheetsiin
"""

import argparse
import calendar
import csv
import hashlib
import html
import io
import time
import json
import os
import queue
import re
import shutil
import signal
import socket
import statistics
import sys
import tempfile
import threading
import uuid
from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

# Tiedostolukkoon: fcntl on POSIXissa, msvcrt Windowsissa. Kumpikaan ei ole
# pakollinen — ilman niitä ohjelma toimii, mutta ei huomaa rinnakkaista ajoa.
try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

# Ohjelmatiedostot asuvat koodi/-alihakemistossa ja data sen yläpuolella, jotta
# päivitys on yhden kansion korvaaminen. Vanha litteä asennus (kaikki samassa
# kansiossa) toimii edelleen sellaisenaan.
KOODI = Path(__file__).resolve().parent
KOODIJUURI = KOODI.parent if KOODI.name == "koodi" else KOODI


# Koneen omat asetukset asuvat koodin juuressa, koska se on ainoa paikka joka
# on varmasti konekohtainen: asetukset/ on itse tietokansion sisällä (eikä
# sieltä voisi lukea, missä tietokansio on), ja kotihakemisto on koneen kaikkien
# asennusten yhteinen. Tiedosto ei seuraa mukana repossa eikä päivityksessä.
# Nimi on pari jaetulle asetukset/-kansiolle: siellä ovat asetukset jotka
# seuraavat kirjanpitoa, täällä ne jotka jäävät koneelle. Pääte on .txt eikä
# .ini tai .conf, koska molemmat käyttöjärjestelmät avaavat sen
# kaksoisklikkauksella ilman kysymyksiä — .ini:llä ei ole macOS:ssä
# oletussovellusta lainkaan, ja .conf on kehittäjien tapa, ei kenenkään muun.
PAIKALLISET_TIEDOSTO = "koneen-asetukset.txt"
# Osoitin kirjanpitoon asuu koodin juuressa eikä koodi/-kansiossa, jotta
# päivitys ei hukkaa sitä. Koko kansion korvaaminen hukkaa sen silti, eikä
# tiedosto ole paketissa mukana — se on konekohtainen. Siksi viimeksi toiminut
# polku muistetaan myös kotihakemistoon: se ei ole totuus vaan varmuuskopio,
# jonka turvin ohjelma osaa ehdottaa itsensä takaisin kuntoon sen sijaan että
# aloittaisi tyhjän kirjanpidon väärässä paikassa.
# Muisti on asennuskohtainen, ei konekohtainen: nimessä on koodin juuren
# tiiviste. Muuten koneelle purettu uusi asennus perisi toisen asennuksen
# kirjanpidon — mitä ei voi erottaa hukatun osoittimen palautuksesta, ja
# väärään suuntaan erehtyminen tarkoittaisi vieraan kirjanpidon avaamista.
TIETOKANSIO_MUISTI = (Path.home() / ".rahaputki" /
                      ("tietokansio-" + hashlib.sha1(
                          str(KOODIJUURI).encode("utf-8")).hexdigest()[:10] + ".txt"))
# Aiemmat nimet luetaan yhä ja kirjoitetaan uudella nimellä. Osoitin
# tietokansioon ei saa kadota kesken päivityksen: ilman sitä ohjelma aloittaisi
# tyhjän kirjanpidon väärässä paikassa.
PAIKALLISET_VANHAT = ("paikalliset.txt",)
DATAKANSIO_TIEDOSTO = "datakansio.txt"  # vanhin muoto: pelkkä polku, ei avaimia
# Avaimen vanha nimi. "datakansio" luetaan helposti data/-kansioksi, vaikka
# kyse on kansiosta jonka sisällä data/ on.
AVAINTEN_VANHAT_NIMET = {"datakansio": "tietokansio"}
# Leima kertoo, minkä version ohjelma tiedoston kirjoitti. Se on kommentissa
# eikä avaimena, koska se ei ole käyttäjän asetettavissa: jos versio ei täsmää,
# tiedosto kirjoitetaan uudelleen, ja käsin muutettu arvo katoaisi silloin
# joka tapauksessa. Näin jokainen avain = arvo -rivi on käyttäjän omaa.
PAIKALLISET_LEIMA = re.compile(r"#\s*---\s*Rahaputki\s+(\S+)\s*---")
PAIKALLISET_VARATUT = ("muoto", "versio")  # aiempi muotoavain: ei enää käytössä

PAIKALLISET_OHJE = """\
# Rahaputken paikalliset asetukset — koskevat vain tätä konetta.
#
# Tiedosto on konekohtainen: se ei seuraa päivityksessä (koodi/ korvataan
# kokonaan) eikä pilvisynkassa, joten jokaisella koneella on omansa.
#
# Muoto: avain = arvo, yksi per rivi. Rivi joka alkaa #-merkillä on kommentti.
#
# Tunnetut avaimet:
#   tietokansio  kansio, jonka SISÄLLÄ ovat asetukset/, data/ ja raportit/.
#                Oletus on tämän tiedoston oma kansio, eli kaikki yhdessä
#                paikassa — niin sen kuuluu useimmiten olla. Toisin sanoen:
#                    tietokansio = .
#                Muuta tämä vain jos haluat kirjanpidon eri paikkaan kuin
#                ohjelman, esimerkiksi jaettuun pilvikansioon. Kirjoita polku
#                kokonaisena tai ~/-alkuisena.
#
# Alla oleva versioleima on ohjelman omaa kirjanpitoa: sitä ei tarvitse
# muuttaa, eikä muutoksesta seuraa mitään. Kun ohjelma päivittyy, se
# kirjoittaa tämän tiedoston uudelleen leimoineen ja ohjeineen — omat
# kommenttisi eivät silloin säily, mutta asetuksesi säilyvät.
# --- Rahaputki {versio} ---
"""


def _lue_avainarvot(polku):
    """avain = arvo -rivit sanakirjaksi. Tuntemattomat avaimet säilyvät, jotta
    uudempi versio voi kirjoittaa niitä eikä vanhempi hukkaa niitä."""
    arvot = {}
    try:
        teksti = polku.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return arvot
    for rivi in teksti.splitlines():
        rivi = rivi.strip()
        if not rivi or rivi.startswith("#") or "=" not in rivi:
            continue
        avain, _, arvo = rivi.partition("=")
        arvot[avain.strip().lower()] = arvo.strip()
    return arvot


def _muistettu_tietokansio():
    """Viimeksi toiminut tietokansio kotihakemistosta, tai tyhjä."""
    try:
        arvo = TIETOKANSIO_MUISTI.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    polku = Path(_siisti_polkuarvo(arvo)).expanduser()
    return arvo if arvo and polku.is_dir() else ""


def _muista_tietokansio(polku):
    """Merkitse toimiva tietokansio muistiin. Epäonnistuminen ei haittaa:
    tämä on varmuuskopio, ei tallennus."""
    try:
        TIETOKANSIO_MUISTI.parent.mkdir(parents=True, exist_ok=True)
        # Ei _lyhenna_polku: se suhteuttaa polun datajuureen, ja datajuuresta
        # itsestään tulisi "." — muistiinpano, joka osoittaa mihin tahansa.
        try:
            uusi = "~/" + str(Path(polku).relative_to(Path.home())).replace(os.sep, "/")
        except ValueError:
            uusi = str(polku)
        if _muistettu_tietokansio() != uusi:
            turvakirjoita(TIETOKANSIO_MUISTI, uusi + "\n")
    except (OSError, RuntimeError):
        pass


def _nimea_avaimet(arvot):
    """Vanhalla nimellä kirjoitettu avain luetaan uudella nimellä. Käyttäjän
    tiedostoon ei tarvitse koskea heti: se kirjoitetaan uusiksi seuraavan
    version leiman yhteydessä, ja siihen asti molemmat toimivat."""
    for vanha_nimi, uusi_nimi in AVAINTEN_VANHAT_NIMET.items():
        if vanha_nimi in arvot and uusi_nimi not in arvot:
            arvot[uusi_nimi] = arvot.pop(vanha_nimi)
        else:
            arvot.pop(vanha_nimi, None)
    return arvot


def _lue_paikalliset():
    """Koneen omat asetukset: arvot, luettu muotoversio ja tiedosto josta ne
    tulivat (None jos tiedostoa ei ole — se on täysin normaalia, koska yhden
    kansion asennus ei tarvitse yhtään paikallista asetusta).

    Versio on se, jolla tiedosto on kirjoitettu (tyhjä jos leimaa ei ole, eli
    tiedosto on vanhaa muotoa). Vanha datakansio.txt luetaan yhä: siinä on
    pelkkä polku ilman avainta. varmista_aloitus kirjoittaa sen uudelleen."""
    for nimi in (PAIKALLISET_TIEDOSTO,) + PAIKALLISET_VANHAT:
        polku = KOODIJUURI / nimi
        if not polku.is_file():
            continue
        arvot = _nimea_avaimet(_lue_avainarvot(polku))
        try:
            osuma = PAIKALLISET_LEIMA.search(polku.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            osuma = None
        return arvot, (osuma.group(1) if osuma else ""), polku
    vanhin = KOODIJUURI / DATAKANSIO_TIEDOSTO
    if vanhin.is_file():
        try:
            rivit = vanhin.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            rivit = []
        for rivi in rivit:
            rivi = rivi.strip()
            if rivi and not rivi.startswith("#"):
                return {"tietokansio": rivi}, "", vanhin
        return {}, "", vanhin
    return {}, "", None


def _siisti_polkuarvo(arvo):
    """Polku sellaisena kuin ihminen sen kirjoittaa, poluksi jonka voi avata.

    Leikepöydältä tulee lainausmerkkejä ("…" tai '…'), Finderistä vedetty polku
    kenoviivoittaa välilyönnit, ja komentotulkkiin tottunut kirjoittaa $HOME.
    Mikään näistä ei ole polku sellaisenaan, mutta jokainen on selvästi se mitä
    tarkoitettiin — ja väärin tulkittuna niistä syntyy suhteellinen polku, joka
    liimautuu ohjelman kansion perään aivan väärään paikkaan."""
    arvo = arvo.strip()
    for merkki in ('"', "'"):
        if len(arvo) >= 2 and arvo.startswith(merkki) and arvo.endswith(merkki):
            arvo = arvo[1:-1].strip()
            break
    if os.sep != "\\":  # Windowsissa kenoviiva on erotin, ei suojamerkki
        arvo = arvo.replace("\\ ", " ")
    return os.path.expandvars(arvo)  # $HOME, %USERPROFILE%


def _datajuuri():
    """Kansio, jossa kirjanpito asuu, ja mistä tieto tuli.

    Oletus on sama kuin ennen — kaikki yhdessä kansiossa — joten olemassa olevat
    asennukset toimivat muuttumatta. Asetus on niitä varten, jotka haluavat
    pitää ohjelman git-checkouttina koneen omalla levyllä ja kirjanpidon
    jaetussa pilvikansiossa: silloin koodi päivittyy git pullilla eikä
    pilvisynkka näe .git-hakemistoa lainkaan.

    Kansion voi kertoa kahdella tavalla. Ympäristömuuttuja RAHAPUTKI_DATA
    voittaa, ja se on kätevä kertakokeiluun. Pysyvä tapa on avain tietokansio
    paikallisissa asetuksissa: ne lukee myös kaksoisklikattu käynnistin, joka ei
    näe komentotulkin asetuksia lainkaan.

    Suhteellinen arvo tulkitaan koodin juuresta, ei työhakemistosta, jotta
    kaksoisklikkaus ja komentorivi eivät eroa toisistaan."""
    arvo = _siisti_polkuarvo(os.environ.get("RAHAPUTKI_DATA", ""))
    lahde = "ympäristömuuttuja RAHAPUTKI_DATA"
    if not arvo:
        arvo = _siisti_polkuarvo(PAIKALLISET.get("tietokansio", ""))
        lahde = str(PAIKALLISET_LAHDE)
        if PAIKALLISET_LAHDE is not None and PAIKALLISET_LAHDE.name != DATAKANSIO_TIEDOSTO:
            lahde += " (avain tietokansio)"
    if not arvo:
        return KOODIJUURI, None, ""
    polku = Path(arvo).expanduser()
    if not polku.is_absolute():
        polku = KOODIJUURI / polku
    return polku.resolve(), lahde, arvo


PAIKALLISET, PAIKALLISET_VERSIO, PAIKALLISET_LAHDE = _lue_paikalliset()
DATAJUURI, DATAJUURI_LAHDE, DATAJUURI_ARVO = _datajuuri()

# Inbox on läpikulkupaikka, ei kirjanpitoa: tiliotteet ladataan sillä koneella
# jolla ollaan, ja tuonnin jälkeen ne ovat pääkirjassa. Siksi se jää koneen
# omaan kansioon silloinkin, kun kirjanpito on jaetussa kansiossa — jaettuna se
# olisi vain synkkaa odottavaa läpikulkutavaraa. Yhden kansion asennuksessa
# juuret ovat sama polku, joten mikään ei muutu.
INBOX = KOODIJUURI / "inbox"
ARKISTO = INBOX / "arkisto"
DATA = DATAJUURI / "data"
RAPORTIT = DATAJUURI / "raportit"
ASETUKSET = DATAJUURI / "asetukset"
LEDGER = DATA / "tapahtumat.csv"
SAANNOT = ASETUKSET / "saannot.csv"
CONFIG = ASETUKSET / "config.json"
BUDJETTI = ASETUKSET / "budjetti.csv"
ENV = ASETUKSET / "pankkihaku.env"
TARKISTETTAVAT = RAPORTIT / "tarkistettavat.csv"

# Numerointi alkaa nollasta: tämä on kehitysversio, ei julkaisu. Ensimmäinen
# julkaisu on v1.0. Viimeinen numero kasvaa jokaisella committilla —
# .githooks/pre-commit hoitaa sen, jottei versio jää jälkeen koodista niin kuin
# kävi v125:n kohdalla: kolmisenkymmentä committia samalla numerolla, eikä
# toisella koneella voinut päätellä kumpi koodi siellä ajaa.
VERSIO = "v0.55"

LEDGER_KENTAT = ["id", "pvm", "tili", "summa", "saaja", "selite", "kategoria",
                 "tarkenne", "peruste", "lahde", "tila", "muistiinpano"]
# muistiinpano: käyttäjän oma selite riville. Ei vaikuta luokitteluun eikä
# rivin tunnisteeseen — se on vain sitä varten, että "K-rauta Lanterna 184,75"
# muistetaan puoli vuotta myöhemmin oikein.
# tila: tyhjä = pankin kirjaama, "varaus" = vasta varattu (ei vielä kirjattu)
VARAUS = "varaus"
VARAUKSET = DATA / "varaukset.json"
# Rivit, joista tuonti ei osaa päättää onko kyse uudesta ostoksesta vai pankin
# kahteen kertaan lähettämästä, sekä käyttäjän aiemmat "sama ostos" -vastaukset.
EPAILLYT = DATA / "epaillyt.json"
# Pankkiyhteyden tila on ohjelman havaintoa, ei käyttäjän asetus: milloin
# tililtä viimeksi saatiin tapahtumia ja mihin asti pankin antama valtuutus on
# voimassa. Siksi data/-kansiossa eikä config.jsonissa, jota käyttäjä muokkaa.
PANKKITILA = DATA / "pankkitila.json"
# Pankkiyhteyden loki: milloin rajapintaa kutsuttiin, mitä vastattiin ja kuinka
# kauan siinä meni. Tästä näkee jälkikäteen, miten pankin päivittäinen hakuraja
# oikeasti käyttäytyy — liukuuko ikkuna vai nollautuuko kiintiö — eikä sitä
# tarvitse arvata. Lokiin ei kirjoiteta salaisuuksia: ei tunnuksia, ei
# pyyntöjen runkoja, ei tilinumeroita. Tilin tunnus lyhennetään tiivisteeksi,
# joka erottaa tilit toisistaan mutta ei kelpaa miksikään muuksi.
PANKKILOKI = DATA / "pankkiloki.csv"
PANKKILOKI_KENTAT = ["aika", "toiminto", "kohde", "tulos", "koodi", "kesto_s",
                     "vastaus_tavua", "lisatieto"]
PANKKILOKI_RIVEJA = 2000
# Varaukset vanhenevat: jos hae ei ole käynyt hetkeen, niitä ei pidetä yllä.
VARAUS_VANHENEE_PV = 3
PVM_MUODOT = ["%d.%m.%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%d.%m.%y"]
ENKOODAUKSET = ["utf-8-sig", "utf-8", "iso-8859-1"]

MIN_PYTHON = (3, 9)

# Kansiot ja mallitiedostot, jotka ensikäynnistys luo puolestasi.
ALOITUSKANSIOT = (INBOX, DATA, RAPORTIT, ASETUKSET)
ALOITUSMALLIT = ((CONFIG, "config.esimerkki.json"),
                 (SAANNOT, "saannot.esimerkki.csv"))

# Aiemmat versiot pitivät nämä juuressa; siirretään kerran asetukset-kansioon.
VANHAT_ASETUKSET = (("config.json", CONFIG), ("saannot.csv", SAANNOT),
                    ("budjetti.csv", BUDJETTI), (".env", ENV))


# ------------------------------------------------------- ensikäynnistys

def _varmista_python():
    """Vanha Python antaisi myöhemmin hämärän virheen — kerrotaan se heti selvästi."""
    if sys.version_info < MIN_PYTHON:
        vaadittu = ".".join(str(o) for o in MIN_PYTHON)
        nyt = ".".join(str(o) for o in sys.version_info[:3])
        print(f"Rahaputki vaatii Pythonin version {vaadittu} tai uudemman "
              f"(käytössä {nyt}).\n"
              "Lataa uudempi osoitteesta https://www.python.org/downloads/ "
              "ja käynnistä uudelleen.")
        sys.exit(1)


def _siisti_konsoli():
    """Windowsin konsoli on oletuksena cp1252/cp850, jolloin ä, ✓ ja — kaatuisivat
    UnicodeEncodeError-virheeseen heti kun tuloste ohjataan putkeen tai tiedostoon."""
    for virta in (sys.stdout, sys.stderr):
        try:
            virta.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _paikallinen_env():
    """Konekohtainen pankkihaku.env koodin juuressa.

    Merkitystä vain silloin, kun data on erotettu omaan kansioonsa
    (RAHAPUTKI_DATA). Tunnukset osoittavat yksityisavaimeen, joka on
    tarkoituksella vain yhdellä koneella, joten ne eivät kuulu jaettuun
    pilvikansioon vaan sen koneen omaan hakemistoon."""
    if DATAJUURI == KOODIJUURI:
        return None
    return KOODIJUURI / "pankkihaku.env"


def _env_polku():
    """Pankkihaun tunnukset. Erotetussa asennuksessa ensin koneen oma tiedosto,
    muuten asetukset/pankkihaku.env (näkyvä nimi); vanhat piilotetut paikat
    luetaan yhä, jos sellainen on jäljellä."""
    paikallinen = _paikallinen_env()
    if paikallinen is None:
        paikallinen = ENV
    for polku in (paikallinen, ENV, ASETUKSET / ".env", DATAJUURI / ".env"):
        if polku.is_file():
            return polku
    return _paikallinen_env() or ENV


def _palauta_tietokansio():
    """Osoitin puuttuu, mutta kone muistaa viimeksi toimineen kansion.

    Näin käy, kun päivityksessä korvataan koko kansio eikä vain koodi/. Ilman
    palautusta ohjelma aloittaisi tyhjän kirjanpidon ohjelman omaan kansioon —
    ja kaksi rinnakkaista pääkirjaa on pahempi vika kuin mikään virheilmoitus.
    Palautus tehdään, ei kysytä: kysymys ei ole kaksoisklikkaajan tavoitettavissa
    eikä vastaus voisi olla mikään muu."""
    # Laukeaa myös silloin kun tiedosto on olemassa mutta osoittaa ohjelman
    # omaan kansioon: koko kansion korvaava päivitys tuo mallipohjan oletuksen
    # käyttäjän oman arvon tilalle, ja lopputulos on sama kuin puuttuva tiedosto.
    if DATAJUURI != KOODIJUURI:
        return
    muistettu = _muistettu_tietokansio()
    if not muistettu:
        return
    kohde = Path(_siisti_polkuarvo(muistettu)).expanduser()
    if kohde.resolve() == KOODIJUURI:
        return
    # Palautetaan vain, jos muistetussa paikassa on kirjanpito eikä täällä ole:
    # muuten yhden kansion asennus, joka on tietoisesti siirtynyt takaisin,
    # vedettäisiin väkisin vanhaan paikkaan.
    if not (kohde / "data" / "tapahtumat.csv").is_file():
        return
    if (KOODIJUURI / "data" / "tapahtumat.csv").is_file():
        return
    try:
        _kirjoita_paikalliset({"tietokansio": muistettu})
    except (OSError, RuntimeError):
        return
    print(f"""
ℹ Osoitin kirjanpitoosi puuttui, mutta tämä kone muisti sen. Palautettu:
  {muistettu}
  (tiedosto {KOODIJUURI / PAIKALLISET_TIEDOSTO})

Näin käy, jos päivityksessä korvataan koko kansio eikä vain koodi/-kansiota.
Käynnistä ohjelma uudelleen, niin se lukee kirjanpitosi oikeasta paikasta.""")
    raise SystemExit(0)


def _varmista_datajuuri():
    """Osoitettu tietokansio on oltava olemassa ennen kuin sinne kirjoitetaan.

    Jos se puuttuu — pilvikansio ei ole vielä latautunut, levy ei ole kiinni,
    polussa on kirjoitusvirhe — kansiorakenne luotaisiin muuten vaiti uuteen
    paikkaan ja kirjanpito alkaisi tyhjästä. Kaksi rinnakkaista pääkirjaa on
    pahempi vika kuin selvä virheilmoitus."""
    if DATAJUURI_LAHDE is None or DATAJUURI.is_dir():
        return
    print(f"Tietokansiota ei löydy: {DATAJUURI}\n"
          f"  asetettu täällä: {DATAJUURI_LAHDE}\n"
          f"  siinä lukee:     {DATAJUURI_ARVO}")
    # Suhteellinen polku on ylivoimaisesti yleisin virhe: unohtunut ~/ liimaa
    # kirjanpidon ohjelman kansion sisään, ja tulokseen ilmestyy kansion nimi
    # kahdesti. Sitä ei arvaa ilman että sen sanoo ääneen.
    if not Path(DATAJUURI_ARVO).expanduser().is_absolute():
        print(f"  Polku on suhteellinen, joten se luettiin ohjelman kansiosta:\n"
              f"  {KOODIJUURI}\n"
              "  Jos tarkoitit kotihakemistoasi, kirjoita eteen ~/ — tai koko\n"
              "  polku alusta asti.")
    print("Tarkista polku, tai luo kansio ensin jos aloitat uuden kirjanpidon.\n"
          "Rahaputki ei aloita tyhjää kirjanpitoa väärään paikkaan.")
    sys.exit(1)


def _kirjoita_paikalliset(arvot):
    """Kirjoittaa koneen omat asetukset uusimmassa muodossa.

    Tiedosto rakennetaan otsikko-ohjeesta ja avaimista, joten käyttäjän omat
    kommentit eivät säily. Se on tietoinen vaihtokauppa: näin ohje tiedoston
    sisällä pysyy ajan tasalla silloinkin kun muoto muuttuu, eikä kukaan lue
    vanhentunutta neuvoa omasta tiedostostaan. Uudelleen kirjoitetaan vain
    muodon päivittyessä, ei joka ajolla."""
    rivit = [PAIKALLISET_OHJE.format(versio=VERSIO)]
    rivit += [f"{avain} = {arvot[avain]}" for avain in sorted(arvot)
              if avain not in PAIKALLISET_VARATUT]
    sisalto = "\n".join(rivit) + "\n"
    turvakirjoita(KOODIJUURI / PAIKALLISET_TIEDOSTO, sisalto)
    return sisalto


def _vain_leima_vaihtui(vanha, uusi):
    """Erosivatko tiedostot vain versioleiman riviltä?"""
    def ilman_leimaa(teksti):
        return [r for r in (teksti or "").splitlines()
                if not PAIKALLISET_LEIMA.search(r)]
    return ilman_leimaa(vanha) == ilman_leimaa(uusi)


def _paivita_paikalliset():
    """Paikallisten asetusten muoto päivitetään samalla tavalla kuin muidenkin
    asetusten ja pääkirjan: vanha luetaan, uusi kirjoitetaan, eikä käyttäjän
    tarvitse tietää tapahtuneesta muuta kuin yhden rivin.

    Leima kertoo, millä versiolla tiedosto on kirjoitettu. Erillistä
    muotonumeroa ei ole: ohjelman oma versio on jo olemassa, ja kaksi numeroa
    tarkoittaisi kahta asiaa jotka voivat ajautua eri linjoille. Uudelleen
    kirjoitetaan siis päivityksen jälkeen kerran, vaikkei muoto olisi
    muuttunut — se maksaa yhden tiedoston ja pitää tiedoston sisällä olevan
    ohjeen aina saman version kanssa yhtä mieltä.

    Vanha datakansio.txt oli pelkkä polku ilman avainta, eikä siihen olisi
    mahtunut mitään muuta; se luetaan yhä ja kirjoitetaan uuteen tiedostoon."""
    if PAIKALLISET_LAHDE is None:
        return
    if PAIKALLISET_VERSIO == VERSIO and PAIKALLISET_LAHDE.name == PAIKALLISET_TIEDOSTO:
        return
    # Versio kasvaa jokaisella committilla, joten pelkkä leiman vaihtuminen on
    # tavallisin syy tulla tänne. Se ei ole uutinen käyttäjälle: rivi
    # "asetukset päivitetty" joka ainoan päivityksen jälkeen opettaisi vain
    # ohittamaan sen silloinkin kun se kertoo jotain.
    vanha_sisalto = ""
    try:
        vanha_sisalto = PAIKALLISET_LAHDE.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        pass
    try:
        uusi_sisalto = _kirjoita_paikalliset(PAIKALLISET)
    except OSError as e:
        print(f"⚠ Paikallisia asetuksia ei saatu kirjoitettua ({e}).\n"
              f"  {PAIKALLISET_LAHDE.name} kelpaa yhä, joten mikään ei katkennut.")
        return
    vanha = PAIKALLISET_LAHDE.name
    if vanha == PAIKALLISET_TIEDOSTO:
        if _vain_leima_vaihtui(vanha_sisalto, uusi_sisalto):
            return
        print(f"Paikalliset asetukset päivitetty versiolle {VERSIO}.")
        return
    try:
        PAIKALLISET_LAHDE.unlink()
    except OSError:
        pass
    print(f"Paikalliset asetukset päivitetty versiolle {VERSIO}: "
          f"{vanha} → {PAIKALLISET_TIEDOSTO}")


def _siirra_vanhat_asetukset():
    """Siirrä juuressa olleet asetustiedostot asetukset/-kansioon. Ajetaan joka
    kerta, mutta tekee jotain vain kerran: olemassa olevan päälle ei kirjoiteta."""
    siirretyt = []
    for vanha_nimi, uusi in VANHAT_ASETUKSET:
        vanha = DATAJUURI / vanha_nimi
        if vanha.is_file() and not uusi.exists():
            uusi.parent.mkdir(parents=True, exist_ok=True)
            os.replace(vanha, uusi)
            siirretyt.append(f"  {vanha_nimi} -> asetukset/{uusi.name}")
    if siirretyt:
        print("Asetukset siirretty omaan kansioonsa:")
        print("\n".join(siirretyt))


def varmista_aloitus():
    """Luo puuttuvat kansiot ja mallitiedostot. Uusi käyttäjä ei saa törmätä
    traceback-tulosteeseen ennen kuin on edes päässyt alkuun. Olemassa olevaa
    ei kosketa koskaan, joten tämän voi ajaa turvallisesti joka kerta."""
    _palauta_tietokansio()
    _varmista_datajuuri()
    _muista_tietokansio(DATAJUURI)
    _paivita_paikalliset()
    _siirra_vanhat_asetukset()
    ensikerta = not CONFIG.exists()
    for kansio in ALOITUSKANSIOT:
        kansio.mkdir(parents=True, exist_ok=True)
    for kohde, malli_nimi in ALOITUSMALLIT:
        malli = KOODI / malli_nimi
        if not kohde.exists() and malli.exists():
            turvakirjoita_kopio(malli, kohde)
            print(f"Luotu {kohde.parent.name}/{kohde.name} tiedostosta {malli_nimi} "
                  "— muokkaa omaksesi kun haluat.")
    if not CONFIG.exists():
        print(f"config.json puuttuu kansiosta {DATAJUURI}, eikä mallipohjaa "
              f"(config.esimerkki.json) löydy kansiosta {KOODI}.\n"
              "Lataa työkalu uudelleen kokonaisena pakettina.")
        sys.exit(1)
    if ensikerta:
        erillinen = KOODI != KOODIJUURI
        koodirivi = ("  koodi/      ohjelma; päivitys korvaa vain tämän kansion\n"
                     if erillinen else "")
        ohje = "koodi/OHJE.md" if erillinen else "OHJE.md"
        seuraava = ("Seuraava askel: selain avautuu hetken päästä. Yhdistä pankkisi\n"
                    "napista Yhdistä pankkeihin, tai vie tiliotteet CSV-muodossa\n"
                    f"kansioon inbox/ ja paina Lue tiliotteet.\nTarkemmat ohjeet: {ohje}")
        if DATAJUURI == KOODIJUURI:
            print(f"""
Tervetuloa. Kansio {DATAJUURI.name} on nyt valmis:

  inbox/      <- VIE PANKKIESI CSV-TIEDOSTOT TÄNNE
  asetukset/  kategoriat, säännöt ja budjetti — muokkaa kun haluat
  data/       kirjanpitosi kertyy tänne (tapahtumat.csv on koko totuus)
  raportit/   raportti.html syntyy tänne
{koodirivi}
{seuraava}
""")
        else:
            # Erotettu asennus: kirjanpito on jaetussa kansiossa, ohjelma ja
            # inbox koneen omassa. Yksi yhteinen puu valehtelisi kummastakin,
            # ja juuri tässä kohtaa käyttäjä päättää minne tiliotteet vie.
            print(f"""
Tervetuloa. Kirjanpitosi asuu kansiossa
{DATAJUURI}

  asetukset/  kategoriat, säännöt ja budjetti — muokkaa kun haluat
  data/       kirjanpitosi kertyy tänne (tapahtumat.csv on koko totuus)
  raportit/   raportti.html syntyy tänne

Ohjelma ja inbox jäävät tälle koneelle kansioon
{KOODIJUURI}

  inbox/      <- VIE PANKKIESI CSV-TIEDOSTOT TÄNNE
{koodirivi}
{seuraava}
""")



# ---------------------------------------------------------------- apurit

def lue_config():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def lue_teksti(polku: Path):
    """Lue tiedosto kokeillen yleisimmät enkoodaukset. UTF-8 ensin; jos ei kelpaa,
    valitaan 8-bittisistä (cp1252 / Mac Roman / latin-1) se, joka tuottaa eniten
    suomea ja vähiten roskamerkkejä — Excel Macilla tallentaa usein Mac Romania."""
    import threading
    vahti = threading.Timer(4.0, lambda: print(
        f"⏳ {polku.name}: luku kestää — pilvisynkka (esim. Google Drive) lataa "
        f"tiedostoa? Harkitse kansion merkitsemistä 'Available offline'."))
    vahti.daemon = True
    vahti.start()
    try:
        data = polku.read_bytes()
    finally:
        vahti.cancel()
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    paras, paras_enc, paras_p = None, "?", -10**9
    for enc in ("windows-1252", "mac_roman", "iso-8859-1"):
        try:
            t = data.decode(enc)
        except UnicodeDecodeError:
            continue
        p = sum(t.count(c) for c in "äöåÄÖÅéü€") - sum(t.count(c) for c in "ŠŽšž‰†°¤ƒ√∫")
        if p > paras_p:
            paras, paras_enc, paras_p = t, enc, p
    return paras, paras_enc


@contextmanager
def _hidas_vahti(viesti, sekuntia=4.0):
    """Kertoo käyttäjälle, jos pilvikansio ei vastaa heti.

    Ensimmäinen kosketus Driveen tai iCloudiin voi kestää sekunteja: File
    Provider hakee tiedostot palvelimelta, ja jos toinen kone on juuri
    kirjoittanut pääkirjan ja raportit, luku jonottaa niiden latauksen perässä.
    Ohjelma näyttää silloin jumittuneelta, vaikka se odottaa levyä — ja
    tyhjälle ruudulle painetaan Ctrl-C.

    Viesti tulostuu vain jos odotus venyy. Ajastin on daemon-säie, joten se ei
    pidä prosessia hengissä eikä sillä ole väliä, ehtiikö se koskaan laueta."""
    ajastin = threading.Timer(sekuntia, lambda: print(viesti))
    ajastin.daemon = True
    ajastin.start()
    try:
        yield
    finally:
        ajastin.cancel()


TURVAKIRJOITUS_YRITYKSET = 4


def turvakirjoita(polku, teksti):
    """Kirjoita tiedosto niin, ettei siitä voi jäädä puolikasta.

    Sisältö menee ensin viereiseen tilapäistiedostoon, joka vaihdetaan
    paikalleen yhdellä os.replacella. Keskeytys — kaatuminen, virtakatko,
    pilvisynkka kesken kirjoituksen — jättää siis aina joko vanhan tai uuden
    version, ei koskaan katkaistua.

    Käytetään tiedostoihin, jotka ovat käyttäjän totuus: pääkirja, säännöt,
    config, pankkihaun tunnukset, yhteistalouden tila ja pankista noudetut
    CSV:t. Raportit syntyvät joka ajossa uudelleen, joten niitä ei tarvitse
    suojata.

    Pilvikansiossa (Drive, iCloud, OneDrive) juuri luotu tilapäistiedosto voi
    kadota käsistä ennen kuin se ehditään vaihtaa paikalleen: tiedostojärjestelmä
    on palvelimen välityspalvelin eikä levy, ja se materialisoi tiedostot omaan
    tahtiinsa. Silloin os.replace kaatuu virheeseen "No such file or directory"
    tiedostoon, joka kirjoitettiin rivi sitten. Siksi koko kirjoitus yritetään
    uudelleen muutaman kerran, joka kerta uudella tilapäisnimellä. Vanha versio
    on koko ajan tallessa: replace joko onnistuu tai ei tapahdu lainkaan."""
    polku = Path(polku)
    polku.parent.mkdir(parents=True, exist_ok=True)
    viimeisin = None
    for yritys in range(TURVAKIRJOITUS_YRITYKSET):
        tilapainen = polku.with_name(f"{polku.name}.uusi{os.getpid()}-{yritys}")
        try:
            with open(tilapainen, "w", encoding="utf-8", newline="") as f:
                f.write(teksti)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tilapainen, polku)
            return
        except BaseException as e:
            # Myös Ctrl-C kesken kirjoituksen: tilapäistiedosto siivotaan aina,
            # ja keskeytys päästetään sen jälkeen menemään. Kohdetiedosto on
            # koskematon, koska replacea ei ehditty tehdä.
            try:
                tilapainen.unlink(missing_ok=True)
            except OSError:
                pass
            if not isinstance(e, OSError):
                raise
            viimeisin = e
            if yritys + 1 < TURVAKIRJOITUS_YRITYKSET:
                time.sleep(0.4 * (yritys + 1))
    raise RuntimeError(
        f"Tiedostoa {polku.name} ei saatu kirjoitettua ({viimeisin}).\n"
        f"  Kansio: {polku.parent}\n"
        "  Pilvisynkka voi viedä juuri luodun tiedoston hetkeksi alta. Vanha\n"
        "  versio on tallessa eikä mitään rikkoutunut — kokeile uudelleen.")


def _tilin_summa(ledger, tili, varaukset_mukaan=False):
    """Tilin rivien summa pääkirjassa. Varaukset mukaan vain jos vertailukohta
    (pankin saldo) sisältää nekin."""
    summa = 0.0
    for r in ledger:
        if r.get("tili") != tili:
            continue
        if r.get("tila") == VARAUS and not varaukset_mukaan:
            continue
        try:
            summa += float(r.get("summa") or 0)
        except (TypeError, ValueError):
            continue
    return round(summa, 2)


def _vertailukelpoinen(tyyppi):
    """Kirjattu saldo (ITBD/CLBD) vastaa kirjattuja rivejä. ITAV sisältää myös
    odottavat korttivaraukset — silloin vertailuun otetaan varauksetkin."""
    return str(tyyppi or "").upper().startswith(("ITBD", "CLBD"))


def tasmayta(ledger, cfg, account_id):
    """Vertaa pankin saldoa kirjanpitoon ankkurin kautta.

    Ankkuri on hyväksytty lähtöpiste: saldo, jonka käyttäjä on todennut
    oikeaksi, ja pääkirjan summa sillä hetkellä. Vertailu on niiden erotusten
    vertailu, ei absoluuttinen summa:

        odotettu = ankkurin saldo + (pääkirjan summa nyt − pääkirjan summa ankkurilla)

    Näin päivärajat eivät haittaa: jälkikäteen ilmestynyt vanhalla
    kirjauspäivällä varustettu tapahtuma siirtää odotettua saldoa oikein,
    vaikka se ilmestyisi keskelle historiaa. Absoluuttinen vertailu ei olisi
    mahdollinenkaan, koska pääkirja alkaa tilikohtaisesta alkupäivästä eikä
    tilin avaamisesta."""
    tila = lue_pankkitila().get(str(account_id), {})
    saldo = tila.get("saldo")
    if not isinstance(saldo, (int, float)):
        return {"ok": False, "virhe": "tilin saldoa ei ole haettu"}
    nimi = tila.get("tili") or next(
        (t.get("tili") for t in ((cfg.get("pankkihaku") or {}).get("tilit") or [])
         if str(t.get("account_id")) == str(account_id)), "")
    tyyppi = str(tila.get("saldo_tyyppi", ""))
    varaukset_mukaan = not _vertailukelpoinen(tyyppi)
    summa_nyt = _tilin_summa(ledger, nimi, varaukset_mukaan)
    tulos = {"ok": True, "tili": nimi, "pankissa": round(float(saldo), 2),
             "saldo_tyyppi": tyyppi, "saldo_haettu": tila.get("saldo_haettu", ""),
             "varaukset_mukana": varaukset_mukaan,
             "kirjanpito_summa": summa_nyt}
    if not isinstance(tila.get("ankkuri_saldo"), (int, float)):
        tulos.update(ankkuri=None, odotettu=None, ero=None)
        return tulos
    odotettu = round(float(tila["ankkuri_saldo"])
                     + (summa_nyt - float(tila.get("ankkuri_summa") or 0)), 2)
    tulos.update(ankkuri={"saldo": tila["ankkuri_saldo"], "pvm": tila.get("ankkuri_pvm", ""),
                          "summa": tila.get("ankkuri_summa"),
                          "ero": tila.get("ankkuri_ero", 0)},
                 odotettu=odotettu,
                 ero=round(tulos["pankissa"] - odotettu, 2))
    return tulos


def ankkuroi(ledger, cfg, account_id):
    """Hyväksy pankin saldo lähtöpisteeksi. Mahdollinen ero jää muistiin — se
    on tieto siitä, että jotain jäi selvittämättä, eikä sitä pidä hukata."""
    tulos = tasmayta(ledger, cfg, account_id)
    if not tulos.get("ok"):
        return tulos
    paivita_pankkitila(account_id,
                       ankkuri_saldo=tulos["pankissa"],
                       ankkuri_summa=tulos["kirjanpito_summa"],
                       ankkuri_tyyppi=tulos["saldo_tyyppi"],
                       ankkuri_pvm=date.today().isoformat(),
                       ankkuri_ero=tulos.get("ero") or 0,
                       tasmaytetty=date.today().isoformat())
    tulos["ankkuroitu"] = True
    return tulos


def _lokitunnus(teksti):
    """Tilin tunnisteesta lyhyt tiiviste: erottaa tilit toisistaan lokissa,
    mutta ei ole tilin tunnus eikä palaudu siksi."""
    return hashlib.sha1(str(teksti).encode("utf-8")).hexdigest()[:8]


def _lokipolku(polku):
    """Rajapintapolku lokiin: tilin uid korvataan tiivisteellä ja kyselyosa
    pudotetaan (siellä on päivämäärärajat ja sivutusavaimet, ei asiaa lokiin)."""
    polku = str(polku).partition("?")[0]
    osat = [_lokitunnus(o) if len(o) >= 20 else o for o in polku.split("/")]
    return "/".join(osat)


# Lokiin päätyvästä virhetekstistä siivotaan kaikki, mikä voisi olla tunnus.
# Järjestys on tärkeä: ensin tunnetut muodot (JWT, avain: arvo -parit), sitten
# kaikki riittävän pitkät merkkijonot varmuuden vuoksi. Väärä positiivinen on
# harmiton — lokiin ei tarvita tunnuksia, ei edes vahingossa.
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}(?:\.[A-Za-z0-9_-]+){1,2}")
# "Authorization: Bearer <tunnus>" tarvitsee oman sääntönsä: muuten yleinen
# avain–arvo-sääntö nappaa arvokseen sanan "Bearer" ja jättää tunnuksen näkyviin.
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{6,}")
_AVAINARVO = re.compile(
    r"(?i)\b(bearer|token|access_token|id_token|code|secret|password|authorization|"
    r"api[_-]?key)\b[\"'\s:=]*(?!bearer\b)([A-Za-z0-9._~+/=-]{6,})")
_PITKA = re.compile(r"[A-Za-z0-9_-]{24,}")


def _siivoa_lokiteksti(teksti):
    """Virheen runko lokiin: ei tunnuksia, ei rivinvaihtoja, ei pitkiä pötköjä."""
    teksti = _JWT.sub("<tunnus>", str(teksti or ""))
    teksti = _BEARER.sub("Bearer <poistettu>", teksti)
    teksti = _AVAINARVO.sub(lambda m: f"{m.group(1)} <poistettu>", teksti)
    teksti = _PITKA.sub("<pitkä>", teksti)
    return siisti(teksti)[:200]


def pankkiloki(toiminto, kohde, tulos, koodi="", kesto_s=None, tavuja=None,
               lisatieto=""):
    """Yksi rivi pankkiyhteyden lokiin. Epäonnistuminen ei saa haitata hakua."""
    rivi = {"aika": datetime.now().isoformat(timespec="seconds"),
            "toiminto": toiminto, "kohde": kohde, "tulos": tulos, "koodi": koodi,
            "kesto_s": f"{kesto_s:.2f}" if kesto_s is not None else "",
            "vastaus_tavua": tavuja if tavuja is not None else "",
            "lisatieto": _siivoa_lokiteksti(lisatieto)}
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        uusi = not PANKKILOKI.exists()
        with open(PANKKILOKI, "a", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=PANKKILOKI_KENTAT, delimiter=";")
            if uusi:
                w.writeheader()
            w.writerow(rivi)
        _karsi_pankkiloki()
    except OSError:
        pass


def _karsi_pankkiloki():
    """Loki ei saa kasvaa rajatta. Karsitaan harvakseltaan, ei joka rivillä."""
    try:
        if PANKKILOKI.stat().st_size < 300 * 1024:
            return
        rivit = PANKKILOKI.read_text(encoding="utf-8").splitlines(keepends=True)
        if len(rivit) <= PANKKILOKI_RIVEJA + 1:
            return
        turvakirjoita(PANKKILOKI, rivit[0] + "".join(rivit[-PANKKILOKI_RIVEJA:]))
    except (OSError, ValueError, RuntimeError):
        pass


def lue_pankkitila():
    try:
        with open(PANKKITILA, encoding="utf-8") as f:
            tila = json.load(f)
        return tila if isinstance(tila, dict) else {}
    except (OSError, ValueError):
        return {}


def paivita_pankkitila(account_id, **kentat):
    """Merkitse tilin pankkiyhteydestä tiedetty. Epäonnistuminen ei kaada
    hakua: tämä on tietoa käyttäjälle, ei kirjanpidon totuutta."""
    if not account_id:
        return
    tila = lue_pankkitila()
    tila.setdefault(str(account_id), {}).update(
        {k: v for k, v in kentat.items() if v is not None})
    try:
        turvakirjoita_json(PANKKITILA, tila)
    except (OSError, RuntimeError):
        pass


def _paivia_jaljella(pvm):
    """Päiviä annettuun päivämäärään; None jos päivämäärää ei ole tai se ei jäsenny."""
    if not pvm:
        return None
    try:
        return (date.fromisoformat(str(pvm)[:10]) - date.today()).days
    except ValueError:
        return None


def turvakirjoita_kopio(lahde, kohde):
    """Kopioi tiedosto niin, ettei kohteeksi voi jäädä puolikasta.

    shutil.copy2 kirjoittaa suoraan kohteeseen: keskeytys kesken kopion jättää
    katkaistun tiedoston, jolla on oikea nimi. Varmuuskopiossa se on pahin
    mahdollinen lopputulos — tiedosto näyttää varmuuskopiolta mutta ei ole.
    Kopio menee siis viereen ja vaihdetaan paikalleen yhdellä replacella."""
    kohde = Path(kohde)
    tilapainen = kohde.with_name(f"{kohde.name}.uusi{os.getpid()}")
    try:
        shutil.copy2(lahde, tilapainen)
        os.replace(tilapainen, kohde)
    except BaseException:
        try:
            tilapainen.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def turvakirjoita_json(polku, data):
    turvakirjoita(polku, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _kopion_aika(polku, etuliite):
    try:
        return datetime.strptime(polku.stem[len(etuliite):], "%Y-%m-%d_%H%M%S")
    except (ValueError, IndexError):
        return None


def _karsi_varmuuskopiot(kansio, etuliite, paate, tuoreita=10,
                         paivia=7, viikkoja=8, kuukausia=12):
    """Säilytä tuoreimmat ja lisäksi kunkin päivän, viikon ja kuukauden viimeisin.

    Pelkkä "N tuoreinta" on petollinen turva: yhden iltapäivän aherrus tuottaa
    helposti kymmenen kopiota, jolloin ne kaikki ovat samalta tunnilta eikä
    eilistä ole enää missään. Juuri silloin varmuuskopiota tarvitaan — virhe
    huomataan tyypillisesti vasta seuraavana päivänä."""
    try:
        tiedostot = sorted(kansio.glob(f"{etuliite}*{paate}"))
    except OSError:
        return
    if len(tiedostot) <= tuoreita:
        return
    pidettavat = set(tiedostot[-tuoreita:])
    for avain, maara in ((lambda d: d.strftime("%Y-%m-%d"), paivia),
                         (lambda d: d.strftime("%G-W%V"), viikkoja),
                         (lambda d: d.strftime("%Y-%m"), kuukausia)):
        korit = {}
        for tiedosto in tiedostot:
            aika = _kopion_aika(tiedosto, etuliite)
            if aika is not None:
                korit[avain(aika)] = tiedosto   # nouseva järjestys -> uusin jää koriin
        for kori in sorted(korit)[-maara:]:
            pidettavat.add(korit[kori])
    for tiedosto in tiedostot:
        if tiedosto not in pidettavat:
            try:
                tiedosto.unlink()
            except OSError:
                pass


def varmuuskopioi(polku, etuliite=None):
    """Ottaa talteen minkä tahansa tiedoston samalla sukupolvilogiikalla.

    Pääkirjalla on oma, tiukempi kopiointinsa (_varmuuskopioi_ledger). Tämä on
    niitä tiedostoja varten, jotka sisältävät käsityötä eivätkä synny
    uudelleen pankkidatasta: säännöt ja yhteistalouden tila."""
    polku = Path(polku)
    if not polku.exists():
        return
    etuliite = etuliite or (polku.stem + "_")
    kansio = DATA / "varmuuskopiot"
    kohde = kansio / f"{etuliite}{time.strftime('%Y-%m-%d_%H%M%S')}{polku.suffix}"
    try:
        kansio.mkdir(parents=True, exist_ok=True)
        if not kohde.exists():
            turvakirjoita_kopio(polku, kohde)
    except OSError:
        return
    _karsi_varmuuskopiot(kansio, etuliite, polku.suffix)


def siisti(s):
    return re.sub(r"\s+", " ", (s or "").strip())


def normalisoi(s):
    return siisti(s).lower()


def parsi_summa(raaka, desimaali=","):
    """'−1 975,80 €' -> -1975.80  (kestää €-merkit, välit, unicode-miinuksen)."""
    s = (raaka or "").replace("\u2212", "-").replace("\u00a0", " ").replace("€", "")
    s = s.replace("EUR", "").strip().replace(" ", "")
    if not s:
        raise ValueError("tyhjä summa")
    if desimaali == ",":
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    return round(float(s), 2)


def parsi_pvm(raaka, ensisijainen=None):
    s = siisti(raaka)
    muodot = ([ensisijainen] if ensisijainen else []) + PVM_MUODOT
    for m in muodot:
        try:
            return datetime.strptime(s, m).date()
        except (ValueError, TypeError):
            continue
    raise ValueError(f"päivämäärää ei tunnistettu: {raaka!r}")


def fmt_eur(x):
    """1234.5 -> '1 234,50' (suomalainen muotoilu)."""
    s = f"{x:,.2f}".replace(",", " ").replace(".", ",")
    return s


# ---------------------------------------------------------------- säännöt

def kirjoita_saannot(teksti):
    """Sääntötiedostoon kertyy käsityötä, jota ei saa takaisin pankkidatasta:
    varmuuskopio ennen jokaista kirjoitusta."""
    varmuuskopioi(SAANNOT)
    turvakirjoita(SAANNOT, teksti)


def _saanto_fyysiset(teksti):
    """Sääntötiedoston loogiset rivit: [(fyysinen_rivi_indeksi, osat)].
    Yksi fyysinen rivi = aina yksi tietue, kommentit ja otsikkorivit ohitetaan.
    Sama laskuri kaikille (näyttö, siirto, moottori), jotta #-numerointi täsmää."""
    ulos = []
    for i, rv in enumerate(teksti.splitlines()):
        if not rv.strip() or rv.lstrip().startswith("#"):
            continue
        osat = next(csv.reader([rv], delimiter=";"), [])
        if not osat or not siisti(osat[0]) or normalisoi(osat[0]) == "malli":
            continue
        ulos.append((i, osat))
    return ulos


def lue_saannot():
    """saannot.csv: malli;kategoria. Järjestys ratkaisee (ensimmäinen osuma voittaa).
    Malli on osamerkkijono (kirjainkoosta riippumaton) tai 're:'-alkuinen regex."""
    saannot = []
    if not SAANNOT.exists():
        return saannot
    teksti, _ = lue_teksti(SAANNOT)
    for _, rivi in _saanto_fyysiset(teksti):
        malli = normalisoi(rivi[0])
        kategoria = siisti(rivi[1]) if len(rivi) > 1 else ""
        ehto = siisti(rivi[2]) if len(rivi) > 2 else ""
        if malli.startswith("re:"):
            saannot.append(("re", re.compile(malli[3:], re.IGNORECASE), kategoria, ehto, malli))
        else:
            saannot.append(("osa", malli, kategoria, ehto, malli))
    return saannot


def _ehto_ok(ehto, summa):
    """Summaehto: 'max=50' -> |summa| <= 50, 'min=50' -> |summa| >= 50."""
    if not ehto:
        return True
    try:
        op, raja = ehto.split("=")
        raja = float(raja.replace(",", "."))
    except ValueError:
        return True
    a = abs(float(summa))
    return a <= raja + 1e-9 if op.strip() == "max" else (a >= raja - 1e-9 if op.strip() == "min" else True)


def lue_saannot_raaka():
    """Säännöt näyttömuodossa: [{malli, kategoria, ehto}], kommentit ohitetaan."""
    ulos = []
    if not SAANNOT.exists():
        return ulos
    teksti, _ = lue_teksti(SAANNOT)
    for _, rivi in _saanto_fyysiset(teksti):
        ulos.append({"malli": siisti(rivi[0]), "kategoria": siisti(rivi[1]) if len(rivi) > 1 else "",
                     "ehto": siisti(rivi[2]) if len(rivi) > 2 else ""})
    return ulos


def poista_saanto(malli, kategoria="", ehto=""):
    """Poista sääntö(t), joiden malli (+ kategoria/ehto jos annettu) täsmää. Palauttaa määrän."""
    if not SAANNOT.exists():
        return 0
    teksti, _ = lue_teksti(SAANNOT)
    m_n, k_n, e_n = normalisoi(malli), siisti(kategoria).lower(), siisti(ehto).lower()
    jaa, poistettu = [], 0
    for rivi in teksti.splitlines():
        osat = next(csv.reader([rivi], delimiter=";"), [])
        if (osat and not rivi.startswith("#") and normalisoi(osat[0]) == m_n
                and (not k_n or (len(osat) > 1 and siisti(osat[1]).lower() == k_n))
                and (not e_n or (len(osat) > 2 and siisti(osat[2]).lower() == e_n))):
            poistettu += 1
            continue
        jaa.append(rivi)
    if poistettu:
        kirjoita_saannot("\n".join(jaa) + "\n")
    return poistettu


def _riisu(malli):
    """Mallin ydin vertailua varten: re:-etuliite ja \\b-merkit pois."""
    m = normalisoi(malli)
    if m.startswith("re:"):
        m = m[3:]
    return m.replace("\\b", "").replace("\\", "")


def _sijoituskohta(mallit, uusi_malli):
    """Indeksi, jonka EDELLE tarkempi sääntö kuuluu (None = loppuun).
    Tarkempi = uusi malli sisältää olemassa olevan mallin ytimen."""
    uusi_r = _riisu(uusi_malli)
    for i, m in enumerate(mallit):
        vanha_r = _riisu(m)
        if vanha_r and vanha_r != uusi_r and vanha_r in uusi_r:
            return i
    return None


def lisaa_saanto(malli, kategoria, ehto=""):
    """Lisää sääntö: yleissääntöä tarkempi malli sijoitetaan automaattisesti
    sen edelle (poikkeus voittaa), muuten loppuun."""
    rivi_uusi = ";".join([malli, kategoria] + ([ehto] if ehto else []))
    if not SAANNOT.exists():
        kirjoita_saannot("malli;kategoria\n" + rivi_uusi + "\n")
        return True
    teksti, _ = lue_teksti(SAANNOT)
    rivit = teksti.splitlines()
    # Täsmälleen sama sääntö jo olemassa? Ei kahdennnusta.
    m_uusi, k_uusi, e_uusi = normalisoi(malli), siisti(kategoria).lower(), siisti(ehto).lower()
    for _, osat in _saanto_fyysiset(teksti):
        if (normalisoi(osat[0]) == m_uusi
                and siisti(osat[1] if len(osat) > 1 else "").lower() == k_uusi
                and siisti(osat[2] if len(osat) > 2 else "").lower() == e_uusi):
            return False
    saanto_rivit = []  # (rivinumero, malli)
    for i, rv in enumerate(rivit):
        if not rv.strip() or rv.startswith("#"):
            continue
        osat = next(csv.reader([rv], delimiter=";"), [])
        if osat and siisti(osat[0]) and normalisoi(osat[0]) != "malli":
            saanto_rivit.append((i, osat[0]))
    kohta = _sijoituskohta([m for _, m in saanto_rivit], malli)
    if kohta is None:
        rivit.append(rivi_uusi)
    else:
        rivit.insert(saanto_rivit[kohta][0], rivi_uusi)
    kirjoita_saannot("\n".join(rivit) + "\n")
    return True


def siirra_saanto(malli, kategoria="", ehto="", suunta=-1, kohde_sija=None):
    """Siirrä sääntöä askel ylös/alas (suunta) tai suoraan sijaintiin (kohde_sija, 1-pohjainen)."""
    if not SAANNOT.exists():
        return False
    teksti, _ = lue_teksti(SAANNOT)
    rivit = teksti.splitlines()
    m_n, k_n = normalisoi(malli), siisti(kategoria).lower()
    indeksit = []
    kohde = None
    for i, osat in _saanto_fyysiset(teksti):
        indeksit.append(i)
        if (kohde is None and normalisoi(osat[0]) == m_n
                and (not k_n or (len(osat) > 1 and siisti(osat[1]).lower() == k_n))):
            kohde = len(indeksit) - 1
    if kohde is None:
        return False
    if kohde_sija is not None:
        t = max(0, min(len(indeksit) - 1, int(kohde_sija) - 1))
        if t == kohde:
            return True
        a = indeksit[kohde]
        sisalto = rivit[a]
        del rivit[a]
        rivit.insert(indeksit[t], sisalto)
        kirjoita_saannot("\n".join(rivit) + "\n")
        return True
    naapuri = kohde + (1 if suunta > 0 else -1)
    if naapuri < 0 or naapuri >= len(indeksit):
        return False
    a, b = indeksit[kohde], indeksit[naapuri]
    rivit[a], rivit[b] = rivit[b], rivit[a]
    kirjoita_saannot("\n".join(rivit) + "\n")
    return True


def luokittele(rivi, saannot, omat_ibanit):
    teksti = normalisoi(f"{rivi['saaja']} {rivi['selite']}")
    summa = rivi.get("summa", 0.0)
    for tyyppi, malli, kategoria, ehto, raaka in saannot:
        osuu = malli.search(teksti) if tyyppi == "re" else (malli in teksti)
        if osuu and _ehto_ok(ehto, summa):
            return kategoria, f"sääntö: {raaka}"
    # eksplisiittinen sääntö voittaa; vasta sitten oma-IBAN-heuristiikka
    kohde = (normalisoi(rivi.get("iban", "")) + " " + teksti).replace(" ", "")
    for oma in omat_ibanit:
        oma_n = normalisoi(oma).replace(" ", "")
        if oma_n and oma_n in kohde:
            return "Siirto", "oma tili"
    return "TARKISTA", ""


# ---------------------------------------------------------------- lähteiden tulkinta

def hae_sarake(otsikot, ehdokkaat):
    """Palauta ensimmäinen otsikoista löytyvä ehdokassarake (tai None)."""
    norm = {normalisoi(o): o for o in otsikot}
    if isinstance(ehdokkaat, str):
        ehdokkaat = [ehdokkaat]
    for e in ehdokkaat:
        if normalisoi(e) in norm:
            return norm[normalisoi(e)]
    return None


def tunnista_lahde(otsikot, cfg):
    """Etsi config.json:sta lähde, jonka tunnistesarakkeet löytyvät otsikkoriviltä."""
    for nimi, l in cfg["lahteet"].items():
        if all(hae_sarake(otsikot, t) for t in l["tunniste_sarakkeet"]):
            return nimi, l
    return None, None


def _rev_eur(s):
    """'-€0.26', '€1,234.56' tai '£18.00 (€20.85)' -> euromäärä floattina."""
    s = (s or "").strip()
    if not s:
        return None
    m = re.search(r"\(([^)]*)\)", s)
    if m:
        s = m.group(1)  # valuuttariveillä euro-vastine suluissa
    s = re.sub(r"[^0-9.\-]", "", s)
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def parsi_revolut_v2(teksti):
    """Revolutin 'consolidated statement v2': monilohkoinen raportti, josta
    poimitaan vain Personal Account -tilien tapahtumataulukot. Taskusiirrot
    (To pocket / To investment account) luokittuvat säännöillä Sijoituksiksi."""
    rivit, varoitukset = [], []
    otsikko, taulussa = "", False
    PVM_ENG = re.compile(r"^[A-Z][a-z]{2} \d{1,2}, \d{4}$")
    for osat in csv.reader(teksti.splitlines()):
        if not osat:
            continue
        eka = (osat[0] or "").strip()
        if taulussa:
            if PVM_ENG.match(eka) and len(osat) >= 4:
                try:
                    pvm = datetime.strptime(eka, "%b %d, %Y").date()
                except ValueError:
                    taulussa = False
                else:
                    summa = _rev_eur(osat[3])
                    if summa is not None:
                        rivit.append({
                            "pvm": pvm, "summa": summa,
                            "saaja": siisti(osat[1]),
                            "selite": siisti(f"{osat[2]} | {otsikko}"),
                            "iban": "", "tili": "Revolut",
                        })
                    continue
            else:
                taulussa = False
        if eka == "Date":
            taulussa = otsikko.startswith("Personal Account")
            continue
        if (eka and eka not in ("Transaction statement", "---------")
                and not eka.startswith("Total") and not PVM_ENG.match(eka)):
            otsikko = eka
    if not rivit:
        varoitukset.append("Revolut consolidated: yhtään tapahtumaa ei löytynyt Personal Account -taulukoista")
    return "revolut_consolidated", rivit, varoitukset


def parsi_tiedosto(polku: Path, cfg):
    """Palauttaa (lahteen_nimi, rivit, varoitukset). Rivi = dict(pvm, summa, saaja, selite, tili, iban)."""
    teksti, enc = lue_teksti(polku)
    varoitukset = []
    ekarivi = teksti.splitlines()[0] if teksti.strip() else ""
    if "Current Accounts Summaries" in ekarivi or '"Transaction statement"' in teksti:
        return parsi_revolut_v2(teksti)
    erotin = ";" if ekarivi.count(";") >= ekarivi.count(",") else ","
    lukija = csv.DictReader(teksti.splitlines(), delimiter=erotin)
    otsikot = lukija.fieldnames or []
    nimi, l = tunnista_lahde(otsikot, cfg)
    if not nimi:
        raise ValueError(
            f"Tuntematon tiedostomuoto: {polku.name}\n"
            f"  Otsikot: {otsikot}\n"
            f"  Lisää sopiva lähde config.json:iin (apuna: python3 kirjanpito.py kurkista {polku.name})"
        )
    s = l["sarakkeet"]
    pvm_sar = hae_sarake(otsikot, s["pvm"])
    summa_sar = hae_sarake(otsikot, s["summa"])
    saaja_sar = hae_sarake(otsikot, s.get("saaja", []))
    selite_sar = [hae_sarake(otsikot, e) for e in s.get("selite", [])]
    selite_sar = [x for x in selite_sar if x]
    iban_sar = hae_sarake(otsikot, s.get("iban", []))
    kulu_sar = hae_sarake(otsikot, s.get("kulu", []))
    tili_sar = hae_sarake(otsikot, s.get("tili", []))
    suodata = l.get("suodata", {})

    rivit = []
    for n, raaka in enumerate(lukija, start=2):
        try:
            ohita = False
            for sar, sallittu in suodata.items():
                oikea = hae_sarake(otsikot, sar)
                if oikea and siisti(raaka.get(oikea, "")) not in sallittu:
                    ohita = True
            if ohita:
                continue
            if not siisti(raaka.get(pvm_sar, "")):
                continue
            summa = parsi_summa(raaka.get(summa_sar, ""), l.get("desimaali", ","))
            if kulu_sar and siisti(raaka.get(kulu_sar, "")):
                summa = round(summa - abs(parsi_summa(raaka.get(kulu_sar), l.get("desimaali", ","))), 2)
            rivit.append({
                "pvm": parsi_pvm(raaka.get(pvm_sar, ""), l.get("pvm_muoto")),
                "summa": summa,
                "saaja": siisti(raaka.get(saaja_sar, "")) if saaja_sar else "",
                "selite": siisti(" ".join(raaka.get(x, "") or "" for x in selite_sar)),
                "iban": siisti(raaka.get(iban_sar, "")) if iban_sar else "",
                "tili": (siisti(raaka.get(tili_sar, "")) if tili_sar else "") or l["tili"],
            })
        except Exception as e:
            varoitukset.append(f"{polku.name} rivi {n}: {e}")
    return nimi, rivit, varoitukset


# ---------------------------------------------------------------- lukitus

# Lukittavia ovat komennot, jotka kirjoittavat pääkirjaa tai sääntöjä. Pelkkä
# katselu (raportti, kurkista, budjetti-ehdotus) ei lukitse mitään: pääkirjan
# lukeminen toiselta koneelta on aina sallittua.
KIRJOITTAVAT = {"aja", "hae", "opi", "luokittele", "siivoa-kopiot", "selaa",
                "tarkista-kortit", "pankkihaku", "netto"}
LUKKO_VANHENEE_MIN = 30
LUKKO_TUNNISTE = None
LUKKO_KOMENTO = None


LUKKO_KOODI = 4  # paluuarvo, josta käynnistin tunnistaa lukon muista virheistä


def _lukko_seis(viesti):
    """Lukon takia perääntyminen ei ole virhe: mitään ei rikkoutunut, ja oikea
    vastaus on odottaa hetki. Käynnistin erottaa sen paluuarvosta, jottei se
    jatka ketjun seuraavaan komentoon — se törmäisi samaan lukkoon ja toistaisi
    saman varoituksen, kuin ohjelma ei olisi kuullut ensimmäistä."""
    print(viesti, file=sys.stderr)
    raise SystemExit(LUKKO_KOODI)


def _paikallinen_lukko():
    """Saman koneen rinnakkaiset ajot: käyttöjärjestelmän oma tiedostolukko
    väliaikaiskansiossa. Tämä on aukoton, eikä se voi jäädä roikkumaan —
    käyttöjärjestelmä vapauttaa lukon, kun prosessi päättyy, tapahtui se miten
    tahansa."""
    tunnus = hashlib.sha1(str(DATA.resolve()).encode("utf-8")).hexdigest()[:10]
    polku = Path(tempfile.gettempdir()) / f"rahaputki-{tunnus}.lock"
    try:
        kahva = open(polku, "w", encoding="utf-8")
    except OSError:
        return None
    try:
        if fcntl is not None:
            fcntl.flock(kahva.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        elif msvcrt is not None:
            msvcrt.locking(kahva.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        kahva.close()
        _lukko_seis("⚠ Rahaputki on jo ajossa tällä koneella. Odota että "
                    "edellinen ajo valmistuu.")
    return kahva


def _vapauta_paikallinen(kahva):
    if kahva is None:
        return
    try:
        if fcntl is not None:
            fcntl.flock(kahva.fileno(), fcntl.LOCK_UN)
        elif msvcrt is not None:
            kahva.seek(0)
            msvcrt.locking(kahva.fileno(), msvcrt.LK_UNLCK, 1)
    except (OSError, ValueError):
        pass
    kahva.close()


def _konenimi():
    return re.sub(r"[^A-Za-z0-9_-]+", "-", socket.gethostname() or "") or "kone"


def _lukkotiedosto():
    """Konekohtainen nimi: jokainen kone kirjoittaa vain omaan tiedostoonsa.

    Yhteinen nimi altistaisi kirjoitus-kirjoitus-törmäykselle, jonka pilvisynkka
    ratkaisee joko rinnakkaiskopiolla tai — pahemmin — sillä että viimeinen
    voittaa. Silloin toisen koneen lukko katoaisi äänettömästi. Kilpailijat
    tunnistetaan siksi kansiolistauksesta, ei yhteisestä tiedostosta."""
    return DATA / f".lukko.{_konenimi()}.json"


def _kaikki_lukot():
    ulos = []
    try:
        polut = sorted(DATA.glob(".lukko.*.json"))
    except OSError:
        return ulos
    for polku in polut:
        try:
            with open(polku, encoding="utf-8") as f:
                ulos.append(json.load(f))
        except (OSError, ValueError):
            continue
    return ulos


def _lukon_ika_min(tiedot):
    try:
        alku = datetime.fromisoformat(str(tiedot.get("aloitettu", "")))
    except ValueError:
        return 10 ** 6
    return (datetime.now() - alku).total_seconds() / 60.0


def _kesto(minuutteja):
    """Ikä ihmisen mitassa. "455 min" ei kerro mitään ilman jakolaskua, ja juuri
    lukkoa katsoessa kysymys on nimenomaan siitä, onko tämä hetki sitten vai
    eilinen jäänne."""
    m = int(round(minuutteja))
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m} min"
    d, h = divmod(h, 24)
    return f"{d} vrk {h} h {m} min"


def _lukon_polku(tiedot):
    """Lukkotiedoston koko polku: sen voi poistaa käsin, jos kone on
    lopullisesti poissa.

    Polku on kokonaisena eikä tietokansiosta suhteutettuna. Erotetussa
    asennuksessa "data/.lukko…" on harhaanjohtava: data/ ei ole ohjelman
    kansiossa vaan tietokansiossa, ja sitä lähtee etsimään väärästä paikasta."""
    kone = str(tiedot.get("kone", "")) or "kone"
    return DATA / f".lukko.{kone}.json"


def _jarjestysavain(tiedot):
    """Tasatilanteen ratkaisu: aiemmin aloittanut voittaa, tasapelissä pienempi
    tunniste. Molemmat koneet päätyvät samaan tulokseen ilman neuvottelua."""
    return (str(tiedot.get("aloitettu", "")), str(tiedot.get("tunniste", "")))


def _lue_lukko():
    try:
        with open(_lukkotiedosto(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _kirjoita_lukko(komento, tunniste):
    try:
        turvakirjoita_json(_lukkotiedosto(), {
            "kone": _konenimi(), "pid": os.getpid(), "tunniste": tunniste,
            "komento": komento,
            "aloitettu": datetime.now().isoformat(timespec="seconds")})
    except OSError:
        pass


def _kilpaileva_lukko(tunniste):
    """Toisen koneen tuore lukko, joka voittaa oman — tai None."""
    oma, muut = None, []
    for tiedot in _kaikki_lukot():
        if tiedot.get("tunniste") == tunniste:
            oma = tiedot
        elif _lukon_ika_min(tiedot) < LUKKO_VANHENEE_MIN:
            muut.append(tiedot)
    if oma is None or not muut:
        return None
    paras = min(muut, key=_jarjestysavain)
    return paras if _jarjestysavain(paras) < _jarjestysavain(oma) else None


def _varmista_omistus(tunniste, varmistus_s):
    """Kirjoita, odota, lue: jos toinen kone ehti ensin, perääntymme.

    Tämä ei tee lukosta atomista — pilvisynkan yli se ei voi olla. Se kutistaa
    kilpailuikkunan synkan kierrosajan mittaiseksi ja tekee ratkaisusta
    deterministisen: kumpikin kone laskee saman voittajan, joten kumpikaan ei
    jää odottamaan turhaan."""
    if varmistus_s <= 0:
        return
    time.sleep(varmistus_s)
    voittaja = _kilpaileva_lukko(tunniste)
    if voittaja:
        _lukko_seis(f"⚠ Toinen kone ({voittaja.get('kone', '?')}) ehti ensin "
                    f"({voittaja.get('komento', '?')}). Yritä hetken päästä uudelleen.")


def _lukko_vietiin():
    """Oma lukko on kadonnut kesken ajon — mitä tehdään?

    Syitä on kaksi, eikä niitä voi täältä käsin erottaa toisistaan: toinen kone
    ohitti lukon luvalla, tai pilvisynkka vei tiedoston hetkeksi alta.
    Ensimmäisessä tapauksessa jatkaminen tarkoittaa kahta konetta saman
    pääkirjan kimpussa. Jälkimmäisessä keskeytys on turha, mutta harmiton:
    putki on idempotentti, ja saman ajon voi toistaa sellaisenaan. Siksi
    oletus on keskeyttää, ja jatkaminen vaatii sanotun luvan.

    Selaimesta tulevaa kirjoitusta ei voi kysyä konsolista: käyttäjä katsoo
    selainta, ja pyyntö jäisi roikkumaan odottamaan vastausta, jota kukaan ei
    ole antamassa. Siellä kirjoitus estetään ja syy kerrotaan selaimeen."""
    syy = ("Lukkosi on kadonnut kesken ajon: joko toinen kone otti sen luvalla,\n"
           "  tai pilvisynkka vei tiedoston alta. Jos toinen kone kirjoittaa nyt\n"
           "  samaa pääkirjaa, jatkaminen sekoittaa molempien työn keskenään.")
    if threading.current_thread() is not threading.main_thread():
        print(f"\n⚠ {syy}\n  Kirjoitus estetty.")
        raise RuntimeError("Lukkosi vietiin toisella koneella — kirjoitusta ei "
                           "tehty. Sulje raportti ja aja uudelleen, kun tiedät "
                           "kumpi kone on liikkeellä.")
    print(f"\n⚠ {syy}")
    if _valikko("Mitä tehdään?",
                [("keskeyta", "Keskeytä — pääkirjaan ei kirjoiteta mitään"),
                 ("jatka", "Ota lukko takaisin ja jatka")], oletus=1) != "jatka":
        _lukko_seis("Keskeytetty. Pääkirjaan ei kirjoitettu mitään.")
    _kirjoita_lukko(LUKKO_KOMENTO or "", LUKKO_TUNNISTE)
    print("→ Lukko otettu takaisin, jatketaan.")


def lukon_virkistys():
    """Pitkä ajo (selaa voi olla auki tunteja) pitää lukkonsa tuoreena joka
    kirjoituksella. Samalla tarkistetaan, ettei lukko ole vaihtanut omistajaa
    kesken ajon: jos on, keskeytetään ennen kirjoitusta eikä vasta sen
    jälkeen, kun toisen koneen työ on jo mennyt yli."""
    if LUKKO_TUNNISTE is None:
        return
    voittaja = _kilpaileva_lukko(LUKKO_TUNNISTE)
    if voittaja:
        _lukko_seis(f"⚠ Toinen kone ({voittaja.get('kone', '?')}) otti lukon kesken "
                    f"ajon. Kirjoitus keskeytetty, jotta muutokset eivät mene ristiin.")
    tiedot = _lue_lukko()
    if tiedot is None or tiedot.get("tunniste") != LUKKO_TUNNISTE:
        _lukko_vietiin()
        return
    _kirjoita_lukko(tiedot.get("komento", ""), LUKKO_TUNNISTE)


@contextmanager
def _signaalisuoja():
    """Lopetussignaali käännetään poikkeukseksi, jotta lukko vapautuu.

    Ctrl-C tulee KeyboardInterruptina ja ajaa finally-lohkot, mutta SIGTERM ja
    SIGHUP eivät aja mitään: prosessi vain katoaa ja jättää lukkotiedoston
    jälkeensä. Ne tulevat vastaan tavallisessa käytössä — käyttöjärjestelmän
    sammutus, kill, ikkunan sulkeminen — eikä käyttäjän kuulu tietää, että
    lopettamiseen on kaksi eri tapaa joista toinen jättää sotkun.

    Signaalin voi asettaa vain pääsäikeestä, ja vanha käsittelijä palautetaan
    lopuksi: ohjelma ei ole ainoa, joka niistä voi päättää."""
    def kasittele(numero, _kehys):
        raise SystemExit(f"\nLopetettu (signaali {numero}).")

    vanhat = {}
    for nimi in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, nimi, None)
        if sig is None:
            continue
        try:
            vanhat[sig] = signal.signal(sig, kasittele)
        except (ValueError, OSError, RuntimeError):
            pass  # ei pääsäie tai käyttöjärjestelmä ei tunne signaalia
    try:
        yield
    finally:
        for sig, vanha in vanhat.items():
            try:
                signal.signal(sig, vanha)
            except (ValueError, OSError, RuntimeError):
                pass


@contextmanager
def paakirjalukko(komento, pakota=False):
    """Estää päällekkäiset ajot kahdella tasolla.

    1) Sama kone: käyttöjärjestelmän tiedostolukko. Aukoton.
    2) Eri koneet: neuvoa-antava .lukko-tiedosto tietokansiossa. Pilvisynkan
       viiveen takia se ei voi olla atominen, mutta se muuttaa hiljaisen
       datamenetyksen äänekkääksi varoitukseksi.

    Toinen taso on käytössä vain, jos config.jsonissa on "lukitus": "jaettu".
    Yhden koneen asennus on tavallisin, eikä sen kansioon kannata kirjoittaa
    lukkotiedostoja eikä sen ajoon lisätä odotusta."""
    global LUKKO_TUNNISTE, LUKKO_KOMENTO
    if komento not in KIRJOITTAVAT:
        yield
        return
    DATA.mkdir(parents=True, exist_ok=True)
    kahva = _paikallinen_lukko()
    try:
        cfg = lue_config() or {}
    except (OSError, ValueError):
        cfg = {}
    if siisti(str(cfg.get("lukitus", "kone"))).lower() != "jaettu":
        # Suoja koskee myös yhden koneen tilaa: paikallinen tiedostolukko
        # vapautuu käyttöjärjestelmän toimesta, mutta muut finally-lohkot
        # (esim. selaa-tilan odottava raportti) eivät ajaudu ilman tätä.
        try:
            with _signaalisuoja():
                yield
        finally:
            _vapauta_paikallinen(kahva)
        return
    if not pakota:
        for tiedot in _kaikki_lukot():
            if tiedot.get("kone") == _konenimi():
                continue
            ika = _lukon_ika_min(tiedot)
            if ika < LUKKO_VANHENEE_MIN:
                _vapauta_paikallinen(kahva)
                _lukko_seis(
                    f"⚠ Pääkirja on lukittu: {tiedot.get('kone', '?')} "
                    f"({tiedot.get('komento', '?')}), {_kesto(ika)} sitten.\n"
                    f"  Lukko: {_lukon_polku(tiedot)}\n"
                    f"  Odota että ajo valmistuu ja synkka ehtii perille. Jos lukko on\n"
                    f"  jäänyt jumiin: {_komentorivi()} --pakota {komento}")
            # Vanha lukko on melkein aina jäänne keskeytyneestä ajosta. "Melkein
            # aina" ei silti riitä perusteeksi ohittaa sitä käyttäjän puolesta:
            # jos toinen kone on yhä työn touhussa, molemmat kirjoittavat
            # pääkirjaa yhtä aikaa, ja sen huomaa vasta kun toinen on hävinnyt.
            # Kysytään siis, ja oletus on ettei ohiteta. Putkitetussa ajossa
            # kysymys jää vastaamatta ja oletus pitää — se on oikea suunta.
            print(f"⚠ Toisen koneen lukko on vanha: {tiedot.get('kone', '?')} "
                  f"({tiedot.get('komento', '?')}), {_kesto(ika)} sitten.\n"
                  f"  Lukko: {_lukon_polku(tiedot)}\n"
                  "  Yleensä ajo on keskeytynyt ja lukko jäänyt roikkumaan.\n"
                  "  Jos se sen sijaan on yhä käynnissä, ohittaminen tarkoittaa\n"
                  "  kahta konetta saman pääkirjan kimpussa yhtä aikaa.")
            if not _kylla("Ohitetaanko vanha lukko?", oletus=False):
                _vapauta_paikallinen(kahva)
                _lukko_seis("Ei ohitettu. Yritä uudelleen kun toinen ajo on "
                            f"valmis — tai {_komentorivi()} --pakota {komento}")
            # Keskeytyneen ajon jättämä lukko ei vanhene pois itsestään, joten
            # ilman poistoa sama kysymys toistuisi joka ajolla. Poistetaan vasta
            # luvan saatuaan — se on koko luvan sisältö.
            try:
                (DATA / f".lukko.{tiedot.get('kone', '')}.json").unlink()
            except OSError:
                pass
            print(f"→ Vanha lukko ({tiedot.get('kone', '?')}) ohitettu luvallasi.")
    tunniste = uuid.uuid4().hex
    _kirjoita_lukko(komento, tunniste)
    try:
        varmistus = float(cfg.get("lukko_varmistus_s", 3))
    except (TypeError, ValueError):
        varmistus = 3.0
    try:
        _varmista_omistus(tunniste, varmistus)
    except SystemExit:
        _lukkotiedosto().unlink(missing_ok=True)
        _vapauta_paikallinen(kahva)
        raise
    LUKKO_TUNNISTE, LUKKO_KOMENTO = tunniste, komento
    try:
        with _signaalisuoja():
            yield
    finally:
        # Lukkotiedoston nimessä on koneen nimi, ja saman koneen rinnakkaiset
        # ajot estää jo paikallinen tiedostolukko — poistettava tiedosto on siis
        # aina oma. Sitä ei tarvitse lukea, ja juuri lukeminen oli se hidas
        # operaatio, joka sai pilvikansiossa ohjelman näyttämään jumittuneelta
        # sulkemisen jälkeen: käyttäjä painoi Ctrl-C:tä toisen kerran, ja lukko
        # jäi roikkumaan kesken poiston. Keskeytys ei saa jättää lukkoa: se
        # nielaistaan täällä ja poisto yritetään uudelleen.
        for _ in range(3):
            try:
                _lukkotiedosto().unlink(missing_ok=True)
                break
            except OSError:
                break
            except KeyboardInterrupt:
                continue
        LUKKO_TUNNISTE, LUKKO_KOMENTO = None, None
        _vapauta_paikallinen(kahva)


# ---------------------------------------------------------------- pääkirja

def lue_ledger():
    if not LEDGER.exists():
        return []
    with open(LEDGER, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def _varmuuskopioi_ledger():
    """Ennen jokaista pääkirjan kirjoitusta: nykyinen versio talteen
    data/varmuuskopiot/-kansioon (säilytys: ks. _karsi_varmuuskopiot).

    Tämä on pääkirjan oma kopiointi eikä yleinen varmuuskopioi, koska
    epäonnistuminen ei saa jäädä huomaamatta: jos kopiota ei saada, koko
    tallennus keskeytetään."""
    if not LEDGER.exists():
        return
    kansio = DATA / "varmuuskopiot"
    kohde = kansio / f"tapahtumat_{time.strftime('%Y-%m-%d_%H%M%S')}.csv"
    viimeisin = None
    for yritys in range(3):
        try:
            kansio.mkdir(parents=True, exist_ok=True)
            if not kohde.exists():
                turvakirjoita_kopio(LEDGER, kohde)
            break
        except OSError as e:
            # Pilvisynkka (esim. Google Drive) voi hetkellisesti viedä kansion alta.
            viimeisin = e
            time.sleep(0.6)
    else:
        raise RuntimeError(
            f"Varmuuskopiota ei saatu kirjoitettua ({viimeisin}) — tallennus keskeytetty "
            f"turvallisuussyistä. Tarkista että kansio {kansio} on olemassa "
            f"(pilvisynkka voi piilottaa sen hetkellisesti; kokeile uudelleen).")
    _karsi_varmuuskopiot(kansio, "tapahtumat_", ".csv")


# Selaa-tila ei kirjoita raporttia levylle joka sivunlatauksella (se olisi lähes
# megatavu pilvikansiaan per lataus). Tiedosto on silti se, jonka puhelin avaa
# Drivestä, joten sen pitää seurata muutoksia — vain hitaammin. Kirjoitus
# ajastetaan viimeisen muutoksen jälkeen: peräkkäiset luokittelut kuittaantuvat
# yhdellä kirjoituksella, eikä viimeinenkään jää tekemättä.
SELAA_KAYNNISSA = False
RAPORTTI_VIIVE_S = 20.0
_raportti_ajastin = None
_raportti_lukko = threading.Lock()


def _kirjoita_raportti_taustalla():
    try:
        rakenna_raportit(lue_ledger(), lue_config(), kk=13)
    except (OSError, ValueError, RuntimeError, KeyError):
        pass  # raportti syntyy joka tapauksessa seuraavassa ajossa


def _raportti_vanheni():
    """Merkitse levyllä oleva raportti vanhentuneeksi ja ajasta uusi kirjoitus."""
    global _raportti_ajastin
    if not SELAA_KAYNNISSA:
        return
    with _raportti_lukko:
        if _raportti_ajastin is not None:
            _raportti_ajastin.cancel()
        _raportti_ajastin = threading.Timer(RAPORTTI_VIIVE_S,
                                            _kirjoita_raportti_taustalla)
        _raportti_ajastin.daemon = True
        _raportti_ajastin.start()


def kirjoita_ledger(rivit):
    DATA.mkdir(exist_ok=True)
    lukon_virkistys()
    _varmuuskopioi_ledger()
    for r in rivit:
        r["tarkenne"] = siisti(r.get("tarkenne", "")).lower()
        r.setdefault("peruste", "")
        r.setdefault("tila", "")
        r.setdefault("muistiinpano", "")
    rivit.sort(key=lambda r: (r["pvm"], r["tili"], r["id"]))
    puskuri = io.StringIO()
    w = csv.DictWriter(puskuri, fieldnames=LEDGER_KENTAT, delimiter=";")
    w.writeheader()
    w.writerows(rivit)
    turvakirjoita(LEDGER, puskuri.getvalue())
    _raportti_vanheni()


def avain(tili, pvm, summa, saaja):
    return f"{tili}|{pvm}|{summa:.2f}|{normalisoi(saaja)[:40]}"


def tee_id(av, jarjestys):
    return hashlib.sha1(f"{av}#{jarjestys}".encode()).hexdigest()[:10]


# ---------------------------------------------------------------- komennot

# --------------------------------------------------- suojattu yhteys

class VarmenneVirhe(OSError):
    """Koneelta puuttuvat juurivarmenteet, joilla https-yhteyden voi tarkistaa.

    Oma luokka siksi, että selitys kirjoitetaan suomeksi yhteen paikkaan ja se
    näkyy sellaisenaan kaikkialla, missä verkkovirhe muutenkin näytetään —
    OSErrorin perillisenä se osuu jo olemassa oleviin kiinniottoihin."""


def _varmenneohje():
    """Mitä koneella pitää tehdä, jotta juurivarmenteet löytyvät.

    Macin python.org-asentaja ei asenna varmennelistaa, vaan jättää sen
    erilliseen Install Certificates.command -tiedostoon, jota kukaan ei osaa
    avata, koska mikään ei kerro siitä. Etsitään se valmiiksi, jotta ohjeessa
    voi lukea tiedoston oikea sijainti eikä 'jokin tiedosto jossain'."""
    if sys.platform == "darwin":
        loydot = sorted(Path("/Applications").glob(
            "Python 3.*/Install Certificates.command"))
        if loydot:
            return ("Avaa Finderissa Ohjelmat → " + loydot[-1].parent.name +
                    " → Install Certificates.command (kaksoisnapsauta) ja "
                    "käynnistä Rahaputki sen jälkeen uudelleen.")
        return ("Avaa Pääte ja aja: python3 -m pip install certifi — "
                "käynnistä Rahaputki sen jälkeen uudelleen.")
    if os.name == "nt":
        return ("Windowsissa syy on useimmiten yrityksen välityspalvelin tai "
                "virustorjunta, joka avaa suojatun yhteyden omalla "
                "varmenteellaan; pyydä sen juurivarmenne IT-tuelta. Muuten "
                "auttaa komentokehotteessa: python -m pip install certifi")
    return "Asenna järjestelmän juurivarmenteet (ca-certificates)."


def _verkkovirhe(e):
    """Verkkovirhe siinä muodossa, jossa se kannattaa näyttää käyttäjälle.

    Varmennevirhe on oma tapauksensa: se ei kerro pankista, tunnuksista eikä
    tokenista mitään, koska yhteyttä ei ehditty ottaa. Ilman tätä käyttäjä
    näkee rekisteröinnin tilalla rivin '[SSL: CERTIFICATE_VERIFY_FAILED] …
    (_ssl.c:997)' ja etsii vikaa juuri niistä asioista, jotka ovat kunnossa.
    Muut verkkovirheet palautetaan sellaisenaan."""
    import ssl
    if not (isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError)
            or "CERTIFICATE_VERIFY_FAILED" in str(e)):
        return e
    return VarmenneVirhe(
        "suojattua yhteyttä ei voitu tarkistaa, koska tältä koneelta puuttuvat "
        "juurivarmenteet. Vika ei ole tunnuksissa eikä pankissa: yhteyttä ei "
        "ehditty ottaa. " + _varmenneohje())


_SSL_KONTEKSTI = None


def _ssl_konteksti():
    """Yhteyskonteksti, joka löytää juurivarmenteet myös vajaalta Pythonilta.

    certifi ei ole riippuvuus eikä sitä asenneta täältä käsin: jos se sattuu
    olemaan koneella (moni muu ohjelma tuo sen mukanaan), sitä käytetään
    silloin kun Pythonin oma varmennevarasto on tyhjä. Muuten mennään
    Pythonin omilla varmenteilla kuten ennenkin."""
    global _SSL_KONTEKSTI
    if _SSL_KONTEKSTI is None:
        import ssl
        _SSL_KONTEKSTI = ssl.create_default_context()
        if not _SSL_KONTEKSTI.cert_store_stats().get("x509_ca"):
            try:
                import certifi
                _SSL_KONTEKSTI = ssl.create_default_context(cafile=certifi.where())
            except (ImportError, OSError, ValueError):
                pass
    return _SSL_KONTEKSTI


GC_API = "https://bankaccountdata.gocardless.com/api/v2"


def _env_salaisuudet():
    """GC_SECRET_ID/GC_SECRET_KEY ympäristöstä tai .env-tiedostosta (avain=arvo-rivit)."""
    arvot = {"GC_SECRET_ID": os.environ.get("GC_SECRET_ID", ""),
             "GC_SECRET_KEY": os.environ.get("GC_SECRET_KEY", "")}
    env = _env_polku()
    if env.exists():
        for rv in env.read_text(encoding="utf-8").splitlines():
            if "=" in rv and not rv.lstrip().startswith("#"):
                k, _, v = rv.partition("=")
                k, v = k.strip(), v.strip()
                if k in arvot and not arvot[k]:
                    arvot[k] = v
    return arvot


def gc_nouda(account_id, cfg):
    """Nouda tilin tapahtumat GoCardless Bank Account Data -rajapinnasta.
    HUOM: kirjoitettu dokumentaation mukaan, EI testattu livenä (uusien
    tunnusten luonti oli palvelussa tauolla 7/2026). Mock-adapteri kattaa
    kaiken tämän jälkeisen putken."""
    import urllib.error
    import urllib.request
    sal = _env_salaisuudet()
    if not sal["GC_SECRET_ID"] or not sal["GC_SECRET_KEY"]:
        raise ValueError("GC_SECRET_ID / GC_SECRET_KEY puuttuvat (.env tai ympäristömuuttujat)")

    def _kutsu(polku, runko=None, token=None):
        data = json.dumps(runko).encode() if runko is not None else None
        req = urllib.request.Request(GC_API + polku, data=data,
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=30,
                                        context=_ssl_konteksti()) as v:
                return json.loads(v.read().decode())
        except urllib.error.URLError as e:
            raise _verkkovirhe(e) from e

    tok = _kutsu("/token/new/", {"secret_id": sal["GC_SECRET_ID"],
                                 "secret_key": sal["GC_SECRET_KEY"]})["access"]
    return _kutsu(f"/accounts/{account_id}/transactions/", token=tok)


EB_API = "https://api.enablebanking.com"


def _eb_asetukset():
    """EB_APP_ID ja EB_KEY_PATH (.pem) ympäristöstä tai .env-tiedostosta.

    EB_SOVELLUS_OK on sen sovelluksen tunnus, jonka käyttäjä on nimenomaan
    hyväksynyt tälle asennukselle. Sitä vasten vaiheen 2 varoitukset
    vaimennetaan: tietoinen valinta kysytään kerran, ei joka ajolla."""
    arvot = {"EB_APP_ID": os.environ.get("EB_APP_ID", ""),
             "EB_KEY_PATH": os.environ.get("EB_KEY_PATH", ""),
             "EB_SOVELLUS_OK": os.environ.get("EB_SOVELLUS_OK", "")}
    env = _env_polku()
    if env.exists():
        for rv in env.read_text(encoding="utf-8").splitlines():
            if "=" in rv and not rv.lstrip().startswith("#"):
                k, _, v = rv.partition("=")
                if k.strip() in arvot and not arvot[k.strip()]:
                    arvot[k.strip()] = v.strip()
    return arvot


def eb_jwt(app_id, avain_pem):
    """Enable Bankingin vaatima RS256-JWT: kid = sovelluksen id."""
    try:
        import jwt
    except ImportError:
        raise ValueError("asenna ensin: pip install pyjwt cryptography")
    nyt = int(time.time())
    return jwt.encode({"iss": "enablebanking.com", "aud": "api.enablebanking.com",
                       "iat": nyt, "exp": nyt + 3600},
                      avain_pem, algorithm="RS256", headers={"kid": app_id})


def eb_token():
    a = _eb_asetukset()
    env = _env_polku()
    if not a["EB_APP_ID"] or not a["EB_KEY_PATH"]:
        raise ValueError(f"EB_APP_ID ja/tai EB_KEY_PATH puuttuvat tiedostosta {env} — "
                         f"ohjattu käyttöönotto: {_komentorivi()} pankkihaku")
    polku = _avainpolku(a["EB_KEY_PATH"])
    if not polku.exists():
        raise ValueError(f"yksityisavainta ei löydy polusta {polku} — "
                         f"tarkista EB_KEY_PATH tiedostossa {env} "
                         "(avain on koneella jolla valtuutus tehtiin), tai aja "
                         f"'{_komentorivi()} pankkihaku --uusi-sovellus'")
    return eb_jwt(a["EB_APP_ID"], polku.read_text(encoding="utf-8"))


class EBVirhe(ValueError):
    def __init__(self, koodi, runko):
        super().__init__(f"EB vastasi {koodi}: {runko}")
        self.koodi, self.runko = koodi, runko


def _eb_kutsu(polku, token, runko=None):
    import urllib.request
    import urllib.error
    data = json.dumps(runko).encode() if runko is not None else None
    req = urllib.request.Request(EB_API + polku, data=data,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    kohde = _lokipolku(polku)
    toiminto = ("POST " if data is not None else "GET ") + kohde
    alku = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30,
                                    context=_ssl_konteksti()) as v:
            vastaus = v.read()
            pankkiloki(toiminto, kohde, "ok", v.status, time.time() - alku, len(vastaus))
            return json.loads(vastaus.decode())
    except urllib.error.HTTPError as e:
        try:
            teksti = e.read().decode()[:300]
        except OSError:
            teksti = ""
        # Rajan ylityksessä pankki kertoo usein milloin seuraava haku sallitaan.
        # Juuri se vastaa kysymykseen, jota muuten joutuisi arvailemaan.
        odota = ""
        try:
            for otsake in ("Retry-After", "X-RateLimit-Reset", "RateLimit-Reset"):
                if e.headers and e.headers.get(otsake):
                    odota = f"{otsake}={e.headers.get(otsake)} "
        except (AttributeError, TypeError):
            pass
        pankkiloki(toiminto, kohde, "virhe", e.code, time.time() - alku,
                   len(teksti), odota + teksti)
        raise EBVirhe(e.code, teksti) from e
    except OSError as e:
        pankkiloki(toiminto, kohde, "katkos", "", time.time() - alku, None, str(e))
        raise _verkkovirhe(e) from e


def eb_riveiksi(data, kerro=None, varaukset=None):
    """Enable Bankingin tapahtumamuoto -> {pvm, summa, saaja, selite}.

    Nollasummaiset (rauenneet varaukset) ohitetaan. Kirjautumattomat (PDNG)
    eivät kelpaa pääkirjaan sellaisenaan, mutta ne kerätään `varaukset`-listaan,
    josta aja pitää niitä yllä väliaikaisina riveinä. `kerro` saa yhteenvedon
    ohitetuista, jotta mitään ei tapahdu hiljaa."""
    ulos = []
    ohitetut = Counter()
    nahdyt = set()
    for tx in data.get("transactions", []) or []:
        # entry_reference on pankin oma tapahtumatunniste. Sama tunniste, päivä
        # ja summa kahdesti samassa vastauksessa on sama tapahtuma (sivutus voi
        # toistaa rivin). reference_number ei kelpaa tähän: se on maksajan
        # viite, ja samalla viitteellä voi maksaa kahdesti.
        tunniste = siisti(str(tx.get("entry_reference") or ""))
        if tunniste:
            sama = (tunniste, str(tx.get("status") or ""),
                    str(tx.get("booking_date") or tx.get("transaction_date") or ""),
                    str((tx.get("transaction_amount") or {}).get("amount")),
                    str(tx.get("credit_debit_indicator") or ""))
            if sama in nahdyt:
                ohitetut["toisto"] += 1
                continue
            nahdyt.add(sama)
        try:
            pvm = date.fromisoformat(str(tx.get("booking_date") or tx.get("value_date")
                                         or tx.get("transaction_date")))
            summa = round(float(tx.get("transaction_amount", {}).get("amount")), 2)
        except (TypeError, ValueError):
            ohitetut["tulkitsematon"] += 1
            continue
        tila = siisti(str(tx.get("status") or "")).upper()
        kirjattu = not tila or tila in ("BOOK", "BOOKED")
        if not kirjattu and varaukset is None:
            # Varaus, ei vielä kirjaus: summa ja päivä voivat vielä muuttua, ja
            # kirjautuessaan se tulisi eri avaimella toiseen kertaan.
            ohitetut["kirjautumaton"] += 1
            continue
        if summa == 0:
            # Rauennut korttivaraus. Ei rahaa, mutta jäisi ikuisesti
            # odottamaan luokittelua.
            ohitetut["nollasumma"] += 1
            continue
        if str(tx.get("credit_debit_indicator", "")).upper() == "DBIT" and summa > 0:
            summa = -summa
        osap = (tx.get("creditor") if summa < 0 else tx.get("debtor")) or {}
        saaja = siisti(osap.get("name") or (tx.get("creditor") or {}).get("name")
                       or (tx.get("debtor") or {}).get("name") or "")
        rem = tx.get("remittance_information") or []
        if isinstance(rem, str):
            rem = [rem]
        valuutta = siisti(str(tx.get("transaction_amount", {}).get("currency") or ""))
        if valuutta and valuutta.upper() != "EUR":
            ohitetut["muu_valuutta"] += 1
        btc = tx.get("bank_transaction_code")
        if isinstance(btc, dict):
            btc = "/".join(str(x) for x in (btc.get("code"), btc.get("sub_code"),
                                            btc.get("description")) if x)
        viite = tx.get("entry_reference") or tx.get("reference_number") or ""
        tilinro = ((tx.get("creditor_account") or {}).get("iban")
                   or (tx.get("debtor_account") or {}).get("iban") or "")
        osat = [siisti(str(x)) for x in rem if siisti(str(x))]
        if not saaja:
            # Varasaaja viestiosasta. Revolut kertoo vastapuolen muodossa
            # "To <saaja>" / "From <maksaja>" omana viestirivinään — se on
            # oleellisin tieto, kun creditor/debtor puuttuu kokonaan.
            vastapuoli = next((o.split(" ", 1)[1] for o in osat
                               if o[:3].lower() == "to " or o[:5].lower() == "from "), "")
            saaja = (vastapuoli or " ".join(osat))[:40]
        # Viestiosa, joka vain toistaa saajan nimen, ei kerro selitteessä mitään
        # uutta ("Billa 137" + "Billa 137 CARD_PAYMENT") — jätetään pois.
        nimi = normalisoi(saaja)
        jaljelle = [o for o in osat
                    if nimi and normalisoi(o) not in (nimi, f"to {nimi}", f"from {nimi}")]
        selite = siisti(" ".join(str(x) for x in [
            *(jaljelle if nimi else osat), btc, tilinro, tx.get("note"),
            valuutta if valuutta.upper() not in ("", "EUR") else "",
            viite and f"viite {viite}"] if x))
        if not saaja:
            saaja = selite[:40]
        koodi = tx.get("bank_transaction_code")
        laji = siisti(str(koodi.get("code") or "")) if isinstance(koodi, dict) else ""
        rivi = {"pvm": pvm, "summa": summa, "saaja": saaja, "selite": selite,
                "laji": laji}
        if kirjattu:
            ulos.append(rivi)
        else:
            ohitetut["varaus"] += 1
            varaukset.append(rivi)
    if kerro is not None:
        kerro.update(ohitetut)
    return ulos


# PSD2:n tekninen sääntö (RTS 36 art.) velvoittaa pankin sallimaan vain neljä
# hakua vuorokaudessa tiliä kohden silloin kun käyttäjä ei ole itse paikalla.
# Saldo on oma pyyntönsä ja kuluttaa samaa budjettia kuin tapahtumat, joten sitä
# ei haeta koskaan itsestään: se haetaan vain kun käyttäjä sitä pyytää
# (täsmäytys). Sama malli kuin YNABissa — täsmäytys on tietoinen toimitus, ei
# taustalla jyskyttävä tarkistus, ja niukka hakubudjetti kuluu siihen mihin
# käyttäjä sen haluaa kuluvan.


def eb_saldot(account_uid):
    """Tilin saldot rajapinnasta. Palauttaa pankin vastauksen sellaisenaan."""
    return _eb_kutsu(f"/accounts/{account_uid}/balances", eb_token())


def _poimi_saldo(vastaus):
    """Täsmäytykseen kelpaava saldo pankin vastauksesta.

    Saldotyyppejä tulee useita, ja vain osa niistä on vertailukelpoinen
    kirjattujen tapahtumien kanssa:

      ITBD  interim booked   — kirjatut tapahtumat tähän hetkeen. Tämä.
      CLBD  closing booked   — kirjattu edellisen pankkipäivän lopussa.
      ITAV  interim available — sisältää korttivaraukset, jotka eivät ole
                                vielä kirjanpidossa. Ei kelpaa vertailuun.

    OP palauttaa sekä ITAV:n ("Net balance") että ITBD:n ("Gross balance"),
    S-Pankki vain ITBD:n, ja kortit usein pelkän ITAV:n. Palautetaan paras
    saatavilla oleva ja kerrotaan kutsujalle kumpi se oli, jotta raportti voi
    sanoa sen ääneen eikä vertaa omenoita appelsiineihin."""
    saldot = (vastaus or {}).get("balances") or []
    if not isinstance(saldot, list):
        return None

    def _arvo(b):
        m = b.get("balance_amount") or b.get("amount") or {}
        try:
            return round(float(m.get("amount")), 2), siisti(str(m.get("currency", "")))
        except (TypeError, ValueError):
            return None

    for tyyppi_toive in ("ITBD", "CLBD", "ITAV", ""):
        for b in saldot:
            tyyppi = str(b.get("balance_type") or b.get("balanceType") or "").upper()
            if tyyppi_toive and not tyyppi.startswith(tyyppi_toive):
                continue
            arvo = _arvo(b)
            if arvo:
                return {"saldo": arvo[0], "saldo_valuutta": arvo[1],
                        "saldo_tyyppi": tyyppi or "?",
                        "saldo_nimi": siisti(str(b.get("name") or "")),
                        "saldo_hetki": str(b.get("reference_date")
                                           or b.get("last_change_date_time") or ""),
                        "saldo_viimeisin_tapahtuma": str(b.get("last_committed_transaction") or ""),
                        "saldo_kaikki": [{"tyyppi": str(x.get("balance_type") or ""),
                                          "summa": (_arvo(x) or [None])[0],
                                          "nimi": siisti(str(x.get("name") or ""))}
                                         for x in saldot]}
    return None


def _eb_raja(paivia, cfg_alkaen, tili_alkaen):
    """Noudon alkupäivä: enintään `paivia` taakse, ei ennen globaalia eikä
    tilikohtaista alkaen-katkopäivää."""
    raja = date.today() - timedelta(days=max(1, int(paivia)))
    for a in (cfg_alkaen, tili_alkaen):
        a = siisti(str(a or ""))
        if a and a > raja.isoformat():
            try:
                raja = date.fromisoformat(a)
            except ValueError:
                pass
    return raja


def eb_nouda(account_uid, cfg, paivia=89, tili_alkaen=""):
    """Noutaa enintään `paivia` päivän historian. PSD2 sallii yli 90 pv:n
    historian vain tuoreen tunnistautumisen yhteydessä — pidempi pyyntö on
    tyypillinen 422-virheen syy (OP, Revolut). Jatkosivun virhe ei kaada
    noutoa vaan palauttaa siihen asti saadut."""
    tok = eb_token()
    raja = _eb_raja(paivia, cfg.get("alkaen", ""), tili_alkaen)
    kaikki = {"transactions": []}
    jatko = None
    while True:
        polku = (f"/accounts/{account_uid}/transactions?date_from={raja.isoformat()}"
                 + (f"&continuation_key={jatko}" if jatko else ""))
        try:
            data = _eb_kutsu(polku, tok)
        except EBVirhe as e:
            if jatko:
                print(f"⚠ jatkosivu katkesi ({e.koodi}) — {len(kaikki['transactions'])} "
                      f"tapahtumaa saatiin talteen. {e.runko}")
                break
            raise
        kaikki["transactions"] += data.get("transactions", []) or []
        jatko = data.get("continuation_key")
        if not jatko:
            break
    return kaikki


def _siivoa_koodi(s):
    """Poimii ?code=-arvon liimauksesta: kelpaa koko URL, code&state-pötkö tai paljas koodi."""
    s = siisti(s)
    if "code=" in s:
        s = s.split("code=", 1)[1]
    return s.split("&")[0].strip()


def eb_istunto(session_id):
    """Listaa istunnon tilit uid:einesi — valmiit config.jsonin account_id-arvoiksi."""
    tok = eb_token()
    data = _eb_kutsu(f"/sessions/{siisti(session_id)}", tok)
    tilit = data.get("accounts") or []
    if not tilit:
        print("istunnossa ei tilejä (tai vastausmuoto yllätti):")
        print(json.dumps(data, ensure_ascii=False)[:400])
        return
    print(f"Istunnon {siisti(session_id)[:8]}… tilit:")
    for acc in tilit:
        if isinstance(acc, str):
            uid = acc
            try:
                acc = _eb_kutsu(f"/accounts/{uid}/details", tok)
            except EBVirhe as e:
                print(f"  {uid}  (tietoja ei saatu: {e.koodi})")
                continue
        else:
            uid = str(acc.get("uid", "?"))
        aid = acc.get("account_id") or {}
        tunniste = aid.get("iban") or (aid.get("other") or {}).get("identification") or ""
        nimi = acc.get("name") or acc.get("product") or ""
        print(f"  {uid}  {tunniste}  {nimi}".rstrip())
    print('Lisää config.jsonin pankkihaku.tilit-listaan: {"tili": "…", "account_id": "<uid>", "alkaen": "…"}')


# ------------------------------------------- ohjattu käyttöönotto (velho)

EB_KIRJAUTUMINEN = "https://enablebanking.com/sign-in/"
EB_PORTAALI = "https://enablebanking.com/cp/applications"
EB_TESTIPALUU = "https://enablebanking.com/auth_redirect"
# Paikallinen kuuntelija tekee valtuutuksesta kopioinnittoman: pankki palaa
# tähän osoitteeseen, ja _odota_koodi nappaa koodin suoraan selaimesta.
EB_PAIKALLINEN = "http://localhost:8765/callback"
EHDOT = "https://github.com/vsalmens/rahaputki/blob/main/koodi/ehdot"
EB_KUVAUS = "Rahaputki - personal spending tracker running on the user's own computer"
UUID_HAKU = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                       r"[0-9a-f]{4}-[0-9a-f]{12}", re.I)
UUID_KUVIO = re.compile(UUID_HAKU.pattern + "$", re.I)


def _komentorivi():
    """Ohjeissa näytettävä komento sen mukaan, millä koneella ollaan."""
    return "py koodi\\kirjanpito.py" if os.name == "nt" else "python3 koodi/kirjanpito.py"


def _kysy(kysymys, oletus=""):
    """input(), joka ei kaadu putkitettuun tyhjään syötteeseen.

    Palvelimen säikeessä kysyminen on aina virhe: input() jäisi odottamaan
    vastausta, jota kukaan ei ole antamassa, ja pyyntö jäisi roikkumaan
    ikuisesti. Kaatuminen on siinä kohdassa parempi kuin jumi — se näkyy
    käyttäjälle ja korjattavana on yksi puuttuva parametri, ei mysteeri."""
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("kysymystä ei voi esittää palvelimen säikeessä: "
                           + siisti(str(kysymys))[:80])
    try:
        vastaus = siisti(input(kysymys))
    except EOFError:
        return oletus
    return vastaus or oletus


def _valikko(otsikko, vaihtoehdot, oletus=1):
    """Numeroitu valinta. Palauttaa valitun avaimen; Enter ottaa oletuksen."""
    print(f"\n{otsikko}")
    for i, (_, teksti) in enumerate(vaihtoehdot, 1):
        rivit = str(teksti).split("\n")
        merkki = "   (oletus)" if i == oletus else ""
        print(f"  {i}) {rivit[0]}{merkki}")
        for jatko in rivit[1:]:
            print(jatko)
    vastaus = _kysy(f"Valitse numero [{oletus}] ", str(oletus))
    if vastaus.isdigit() and 1 <= int(vastaus) <= len(vaihtoehdot):
        return vaihtoehdot[int(vastaus) - 1][0]
    return vaihtoehdot[oletus - 1][0]


def _kylla(kysymys, oletus=True):
    vastaus = _kysy(f"{kysymys} [{'K/e' if oletus else 'k/E'}] ").lower()
    return oletus if not vastaus else vastaus[0] in "kyj1"


def _odota_enter(teksti="Paina Enter kun olet valmis..."):
    _kysy(f"\n{teksti} ")


def _siivoa_polku(s):
    """Ikkunaan raahattu tiedosto tulee lainausmerkeissä tai kenoviivoin."""
    s = (s or "").strip()
    if len(s) > 1 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
    return s.replace("\\ ", " ").strip()


def _leikepoydalta():
    """Konsoliin liittäminen on monelle hankalaa (etenkin Windowsissa), joten
    luetaan mieluummin itse. Palauttaa None, jos leikepöytää ei saada auki
    lainkaan — silloin kysytään liittämistä eikä luvata mitään turhaan.

    tkinter kuuluu standardikirjastoon, mutta esim. Homebrew-Pythonista se
    puuttuu; siksi perässä on käyttöjärjestelmän oma komento."""
    try:
        import tkinter
        ikkuna = tkinter.Tk()
        ikkuna.withdraw()
        arvo = ikkuna.clipboard_get()
        ikkuna.destroy()
        return siisti(str(arvo))
    except ImportError:
        pass
    except Exception:
        return ""
    import subprocess
    komento = (["powershell", "-NoProfile", "-Command", "Get-Clipboard"]
               if os.name == "nt" else ["pbpaste"] if sys.platform == "darwin"
               else ["xclip", "-selection", "clipboard", "-o"])
    try:
        tulos = subprocess.run(komento, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return siisti(tulos.stdout) if tulos.returncode == 0 else None


def _avaa_selain(url):
    try:
        import webbrowser
        if webbrowser.open(url):
            return True
    except (ImportError, OSError):
        pass
    return False


def _varmista_kirjastot():
    """pyjwt + cryptography ovat pankkihaun ainoa asennettava osa. Asennus
    ajetaan samalla tulkilla jolla ohjelma pyörii, jottei paketti eksy toiseen
    Python-asennukseen. Ei-tekninen käyttäjä ei osaa tehdä tätä käsin."""
    def _loytyy():
        try:
            import jwt  # noqa: F401
            import cryptography  # noqa: F401
            return True
        except ImportError:
            return False

    if _loytyy():
        return True
    print("\nPankkihaku tarvitsee kaksi lisäkirjastoa (pyjwt ja cryptography).")
    if not _kylla("Asennetaanko ne nyt puolestasi?"):
        print("  Voit asentaa ne itse komennolla:")
        print(f"  {Path(sys.executable).name} -m pip install pyjwt cryptography")
        return False
    import subprocess
    for lisa in ([], ["--user"], ["--user", "--break-system-packages"]):
        komento = [sys.executable, "-m", "pip", "install", "--quiet",
                   *lisa, "pyjwt", "cryptography"]
        try:
            tulos = subprocess.run(komento, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"⚠ asennus ei käynnistynyt: {e}")
            break
        if tulos.returncode == 0:
            import importlib
            import site
            try:
                omat = site.getusersitepackages()
            except AttributeError:
                omat = ""
            for polku in ([omat] if isinstance(omat, str) else list(omat or [])):
                if polku and polku not in sys.path:
                    sys.path.append(polku)
            importlib.invalidate_caches()
            if _loytyy():
                print("✓ kirjastot asennettu")
                return True
            print("✓ kirjastot asennettu — käynnistä Rahaputki uudelleen, "
                  "niin ne otetaan käyttöön")
            return False
    print("⚠ automaattinen asennus ei onnistunut. Asenna käsin:")
    print(f"  {Path(sys.executable).name} -m pip install pyjwt cryptography "
          "--break-system-packages")
    return False


AVAINKANSIOT_VIHJE = "asetukset/ tai ~/.rahaputki/"


def _konekansio():
    """Koneen yhteinen avainkansio. Sama kaikille tämän koneen asennuksille,
    joten täältä löytyvä avain ei ole välttämättä tämän asennuksen eikä edes
    saman Enable Banking -tunnuksen sovellus."""
    return Path.home() / ".rahaputki"


def _etsi_avaimet():
    """Etsi yksityisavain vain paikoista, joihin se kuuluu: tämän asennuksen
    asetukset/ ensin, sitten ~/.rahaputki/. Latauskansiota ja työpöytää ei
    kahlata läpi — siellä voi olla muiden palveluiden avaimia, eikä käyttäjän
    salaisuuksia ole syytä skannata. Muualta tulevan avaimen saa raahaamalla.

    Enable Banking nimeää selaimessa luodun avaimen sovelluksen id:llä
    (<uuid>.pem), joten sellainen kertoo myös EB_APP_ID:n — siksi ne ovat
    kansionsa sisällä kärjessä.

    Palauttaa parit (polku, oma): oma=True on tämän asennuksen oma avain.
    Koneen yhteisestä kansiosta löytynyt on jonkin toisen asennuksen, eikä
    sitä oteta käyttöön kysymättä."""
    loydot, nahdyt = [], set()
    for kansio, oma in ((ASETUKSET, True), (_konekansio(), False)):
        try:
            osumat = [p.resolve() for p in kansio.glob("*.pem") if p.is_file()]
        except OSError:
            continue
        osumat.sort(key=lambda p: (not UUID_KUVIO.match(p.stem), p.name))
        for polku in osumat:
            if polku not in nahdyt:
                nahdyt.add(polku)
                loydot.append((polku, oma))
    return loydot


def _kirjoita_env(arvot):
    """Päivitä avain=arvo-rivit pankkihaku.env:iin muuta sisältöä rikkomatta."""
    polku = _env_polku()
    rivit = polku.read_text(encoding="utf-8").splitlines() if polku.exists() else []
    jaljella = dict(arvot)
    ulos = []
    for rivi in rivit:
        avain = rivi.partition("=")[0].strip()
        if avain in jaljella and not rivi.lstrip().startswith("#"):
            ulos.append(f"{avain}={jaljella.pop(avain)}")
        else:
            ulos.append(rivi)
    if not ulos:
        ulos = ["# Rahaputki: pankkihaun tunnukset. Ei jaeta, ei versioida."]
    ulos += [f"{k}={v}" for k, v in jaljella.items()]
    turvakirjoita(polku, "\n".join(ulos) + "\n")
    try:
        os.chmod(polku, 0o600)
    except OSError:
        pass
    return polku


def _lyhenna_polku(polku):
    """Polku kirjoitetaan siirrettävässä muodossa: kansion sisällä olevat
    suhteellisena (kansion saa siirtää ja nimetä uudelleen), kotihakemiston
    alla olevat ~-muodossa. eb_token laajentaa molemmat takaisin."""
    polku = Path(polku)
    try:
        return str(polku.relative_to(DATAJUURI)).replace(os.sep, "/")
    except ValueError:
        pass
    try:
        return "~/" + str(polku.relative_to(Path.home())).replace(os.sep, "/")
    except ValueError:
        return str(polku)


def _avainpolku(arvo):
    """EB_KEY_PATH voi olla suhteellinen (asetukset/…), ~-alkuinen tai
    absoluuttinen. Suhteellinen tulkitaan aina Rahaputken kansiosta, ei
    työhakemistosta — muuten kaksoisklikkaus ja komentorivi eroaisivat.

    Erotetussa asennuksessa katsotaan ensin koneen omaa kansiota: avain on
    konekohtainen, joten sen suhteellinen polku tarkoittaa sielläkin konetta
    eikä jaettua kirjanpitokansiota. Vanha sijainti kelpaa yhä."""
    polku = Path(siisti(str(arvo or ""))).expanduser()
    if polku.is_absolute():
        return polku
    paikallinen = KOODIJUURI / polku
    if DATAJUURI != KOODIJUURI and paikallinen.exists():
        return paikallinen
    return DATAJUURI / polku


PILVIKANSIOT = ("google drive", "googledrive", "my drive", "onedrive", "dropbox",
                "icloud drive", "mobile documents", "nextcloud", "pcloud",
                "jottacloud", "sync.com", "yandexdisk")


def _pilvisynkassa(polku):
    """Karkea mutta riittävä tunnistus: pilvikansiot näkyvät polun nimissä."""
    nimi = str(polku).lower()
    return any(merkki in nimi for merkki in PILVIKANSIOT)


def _avaimen_kohde(pem):
    """Avain kuuluu oletuksena kansioon asetukset/: silloin kaikki on yhdessä
    paikassa ja seuraa kansiota, jos se siirretään tai nimetään uudelleen.

    Poikkeus on pilvisynkattu kansio (Drive, iCloud, OneDrive…): avain on
    lukupääsy tileihin, eikä sitä pidä synkata mihinkään. Silloin se jää
    kotihakemistoon — ja on olemassa vain sillä koneella, mikä on tarkoituskin."""
    if _pilvisynkassa(DATAJUURI):
        return _konekansio() / pem.name, True
    return ASETUKSET / pem.name, False


LATAUSKANSIOT = ("downloads", "lataukset", "desktop", "työpöytä", "tyopoyta")


def _vapaa_nimi(kohde, pem):
    """Portaali lataa avaimen usein nimellä enablebanking.pem, joten kahden
    eri sovelluksen avaimet törmäävät koneen yhteisessä kansiossa. Toisen
    asennuksen avainta ei kirjoiteta yli, vaan uusi saa numeron perään."""
    try:
        if not kohde.exists() or kohde.read_bytes() == pem.read_bytes():
            return kohde
    except OSError:
        return kohde
    for n in range(2, 100):
        ehdokas = kohde.with_name(f"{kohde.stem}-{n}{kohde.suffix}")
        if not ehdokas.exists():
            return ehdokas
    return kohde


def _talleta_avain(pem, siirra=None):
    """Siirrä avain pois Lataukset-kansiosta (jonka ihmiset tyhjentävät)
    sinne, minne se tässä asennuksessa kuuluu.

    siirra=None kysyy (terminaali), True/False päättää kysymättä. Selaimessa
    kysyminen ei ole vaihtoehto: input() jäisi odottamaan HTTP-säikeessä eikä
    kukaan olisi vastaamassa.

    Jos avain jo asuu järkevässä paikassa, se jätetään sinne: sama avain voi
    olla toisenkin asennuksen käytössä, eikä sitä saa siirtää sen alta."""
    kohde, pilvessa = _avaimen_kohde(pem)
    if pem.resolve() == kohde.resolve():
        return kohde
    kohde = _vapaa_nimi(kohde, pem)
    lataus = normalisoi(pem.parent.name) in LATAUSKANSIOT
    if not lataus and not _pilvisynkassa(pem):
        print(f"\n✓ avain on jo turvallisessa paikassa, käytetään sitä sieltä:")
        print(f"  {pem}")
        return pem
    if pilvessa and not _pilvisynkassa(pem) and not lataus:
        print(f"\n✓ avain on jo pilvisynkan ulkopuolella: {pem}")
        return pem
    print(f"\nAvain on nyt: {pem}")
    if pilvessa:
        print("Rahaputken kansio on pilvisynkassa, joten avainta EI tallenneta")
        print(f"sinne. Turvallinen paikka on {kohde} — vain tällä koneella,")
        print("vain sinun luettavissasi. Toisella koneella tarvitset oman kopion.")
    else:
        print(f"Se kuuluu kansioon {kohde.parent} — samaan paikkaan muiden")
        print("asetustesi kanssa, jolloin se seuraa kansiota mukana.")
        print("(Jos siirrät kansion pilvitallennukseen, siirrä avain pois sieltä.)")
    if not (siirra if siirra is not None else _kylla("Siirretäänkö avain sinne?")):
        return pem
    try:
        kohde.parent.mkdir(parents=True, exist_ok=True)
        turvakirjoita_kopio(pem, kohde)
        os.chmod(kohde, 0o600)
    except OSError as e:
        print(f"⚠ siirto ei onnistunut ({e}) — jätetään avain paikalleen")
        return pem
    try:
        os.remove(pem)
    except OSError:
        print(f"ℹ alkuperäistä ei voitu poistaa — poista se itse: {pem}")
    print(f"✓ avain siirretty: {kohde}")
    return kohde


def _talleta_uusi_avain(pem_teksti, app_id):
    """Itse luotu avain suoraan oikeaan paikkaan — se ei käy latauskansiossa."""
    kohde, _ = _avaimen_kohde(Path(f"{app_id}.pem"))
    kohde.parent.mkdir(parents=True, exist_ok=True)
    turvakirjoita(kohde, pem_teksti)
    try:
        os.chmod(kohde, 0o600)
    except OSError:
        pass
    return kohde


def _velho_rekisterointi():
    """Sovelluksen luonti hallintarajapinnan kautta: käyttäjä kopioi
    portaalista valmiin komennon, kaikki muu tapahtuu täällä."""
    print(f"""
Portaalissa on valmis komento, jonka avulla Rahaputki voi luoda sovelluksen
puolestasi. Se on nopein tapa, ja samalla turvallisin: yksityisavain syntyy
tällä koneella eikä käy selaimen tai Lataukset-kansion kautta.

  1. Selain avautuu sivulle {EB_PORTAALI}. Kirjaudu sähköpostiosoitteellasi —
     salasanaa ei ole, vaan saat sähköpostiisi linkin.
  2. Vieritä sivun alaosaan. Siellä lukee, että sovelluksen voi rekisteröidä
     rajapinnan kautta tai "command line interface" -tavalla. Klikkaa tuota
     korostettua tekstiä.
  3. Esiin tulee laatikko, jonka sisältö alkaa sanalla  curl
     Klikkaa laatikkoa, valitse kaikki (Cmd-A / Ctrl-A) ja kopioi (Cmd-C / Ctrl-C).

Komento sisältää kertakäyttöisen, tunnin voimassa olevan tunnuksen. Käsittele
sitä kuin salasanaa: älä lähetä sitä kenellekään.""")
    _avaa_selain(EB_PORTAALI)
    token = ""
    for _ in range(3):
        vastaus = _kysy("\nPaina Enter kun olet kopioinut (luen leikepöydän), "
                        "tai liitä komento tähän: ")
        if not vastaus:
            leike = _leikepoydalta()
            if leike is None:
                print("⚠ leikepöytää ei saada luettua — liitä komento alle")
                continue
            vastaus = leike
        token = _poimi_token(vastaus)
        if token:
            break
        print("⚠ en löytänyt komennosta tunnusta — varmista että kopioit "
              "koko komennon (se alkaa 'curl' ja sisältää 'Bearer')")
    if not token:
        return None
    # Tuotantosovellus vaatii yhteysosoitteen tietosuoja-asioihin. Portaalin
    # lomakkeella se on oma kenttänsä; tässä se on ainoa asia, jota emme voi
    # päätellä puolesta.
    sposti = _kysy("\nSähköpostiosoitteesi tietosuoja-asioita varten "
                   "(Enter = jätä täyttämättä): ")
    print("\nLuodaan avainpari tällä koneella…")
    pem_teksti, varmenne = _luo_avainpari()
    try:
        vastaus = _rekisteroi_sovellus(token, varmenne, gdpr_email=sposti)
    except EBVirhe as e:
        if e.koodi in (401, 403):
            print("⚠ tunnus ei kelvannut (se vanhenee tunnissa). Lataa "
                  "portaalin sivu uudelleen ja kopioi komento uudestaan.")
        else:
            print(f"⚠ sovelluksen luonti epäonnistui ({e.koodi}): {e.runko}")
        return None
    except (OSError, ValueError) as e:
        print(f"⚠ sovelluksen luonti epäonnistui: {e}")
        return None
    app_id = _sovellus_id(vastaus)
    if not app_id:
        print("ℹ sovellus luotiin, mutta en tunnistanut sen tunnusta vastauksesta.")
        app_id = _kysy("Kopioi sovelluksen tunnus (Application ID) portaalista: ")
        if not UUID_KUVIO.match(app_id):
            return None
    polku = _talleta_uusi_avain(pem_teksti, app_id)
    env = _kirjoita_env({"EB_APP_ID": app_id, "EB_KEY_PATH": _lyhenna_polku(polku),
                         "EB_SOVELLUS_OK": app_id})
    print(f"✓ sovellus Rahaputki luotu ({app_id})")
    print(f"✓ yksityisavain: {polku}")
    print(f"✓ tunnukset tallennettu tiedostoon {env.parent.name}/{env.name}")
    return app_id


def _velho_tunnukset(pakota=False):
    """Vaihe 1: sovellus Enable Bankingiin ja sen avain koneelle."""
    nyt = _eb_asetukset()
    if nyt["EB_APP_ID"] and nyt["EB_KEY_PATH"] and not pakota:
        polku = _avainpolku(nyt["EB_KEY_PATH"])
        if polku.exists():
            print(f"✓ tunnukset ovat jo tallessa ({_env_polku()})")
            print(f"  sovellus {nyt['EB_APP_ID']}, avain {polku}")
            if not _kylla("Vaihdetaanko ne toiseen sovellukseen?", oletus=False):
                return True
        else:
            print(f"⚠ avainta ei löydy polusta {polku} — etsitään uusi")
    print(f"""
VAIHE 1/4 — Enable Banking -sovellus (kerran, noin 5 minuuttia)

Enable Banking on suomalainen, Finanssivalvonnan valvoma yritys, jonka
rajapinnan kautta pankit luovuttavat sinulle omat tapahtumasi. Teet sinne
oman kehittäjätunnuksen: silloin tilitietosi kulkevat sinun sovelluksesi
kautta suoraan koneellesi eikä välissä ole muita palveluita.

Jos sinulla ei vielä ole tunnusta: selain avautuu osoitteeseen
{EB_KIRJAUTUMINEN} — anna sähköpostiosoitteesi ja klikkaa linkkiä, jonka saat
sähköpostiisi. Salasanaa ei ole.""")
    # Sovellus on voitu luoda jo aiemmin (toinen kansio, aiempi yritys,
    # portaalin lomake). Silloin ei pidä luoda uutta vaan ottaa se käyttöön.
    # Oletukseksi vanha avain kelpaa vain, jos se on tämän asennuksen oma:
    # ~/.rahaputki/ on koneen kaikkien asennusten yhteinen, ja sieltä poimittu
    # avain veisi uuden asennuksen huomaamatta toisen Enable Banking
    # -tunnuksen sovellukseen — mikä näkyy vasta siinä, ettei sovellusta löydy
    # portaalista eivätkä tilit aktivoidu.
    loydot = _etsi_avaimet()
    omat = [pol for pol, oma in loydot if oma]
    if loydot:
        polut = "\n".join(f"        {_lyhenna_polku(pol)}"
                          + ("" if oma else "   (koneen yhteinen kansio)")
                          for pol, oma in loydot[:3])
        if len(loydot) > 3:
            polut += f"\n        (ja {len(loydot) - 3} muuta)"
        olemassa = ("Käytä sovellusta, joka sinulla jo on\n"
                    "     Avaintiedosto löytyi koneelta:\n" + polut)
        if not omat:
            olemassa += ("\n     Avain ei ole tämän asennuksen vaan koneen yhteisessä"
                         "\n     kansiossa. Valitse tämä vain, jos loit sovelluksen itse"
                         "\n     samalla Enable Banking -tunnuksella, jolla juuri kirjauduit.")
    else:
        olemassa = ("Minulla on jo sovellus — raahaan sen .pem-avaintiedoston tähän\n"
                    f"     (kansioista {AVAINKANSIOT_VIHJE} ei löytynyt avainta)")
    vaihtoehdot = [
        ("uusi", "Luo minulle uusi sovellus (nopein — avain syntyy tällä koneella)"),
        ("olemassa", olemassa),
        ("lomake", "Luon sovelluksen itse portaalin lomakkeella"),
    ]
    valinta = _valikko("Mistä lähdetään liikkeelle?", vaihtoehdot,
                       oletus=2 if omat and not pakota else 1)
    if valinta == "uusi":
        if not _kylla("\nOletko kirjautunut Enable Bankingin portaaliin?", oletus=True):
            _avaa_selain(EB_KIRJAUTUMINEN)
            _odota_enter("Paina Enter kun olet kirjautunut portaaliin...")
        if _velho_rekisterointi():
            return True
        print("\nJatketaan lomakkeella.")
        valinta = "lomake"
    if valinta == "olemassa":
        return _ota_avain_kayttoon(kerro_lomake=False)
    _avaa_selain(EB_PORTAALI)
    print(f"""
Sovelluksen luonti lomakkeella (portaalin sivu API applications):

  1. Valitse ylhäältä "API applications" ja vieritä alas kohtaan
     "Add a new application".
  2. Environment: valitse "Production" (oikea pankki, oikeat tapahtumat).
  3. Avaimen luonti: jätä ensimmäinen vaihtoehto valituksi
     ("Generate in the browser ... and export private key").
  4. Application name: kirjoita  Rahaputki
  5. Allowed redirect URLs: kopioi tämä rivi sellaisenaan:

        {EB_TESTIPALUU}

     Tänne pankki palauttaa sinut tunnistautumisen jälkeen. Sivu näyttää
     tyhjältä lomakkeelta — se on kunnossa: koodi on selaimen
     osoiterivillä, ja Rahaputki kysyy sen sinulta.
  6. Loput kentät ovat vapaaehtoisia, mutta kannattaa täyttää:

        Application description:
          {EB_KUVAUS}
        Email for data protection matters:
          oma sähköpostiosoitteesi (sovellus on sinun, ei kenenkään muun)
        Privacy URL of the application:
          {EHDOT}/tietosuoja.md
        Terms URL of the application:
          {EHDOT}/kayttoehdot.md

  7. Klikkaa "Register". Selain lataa tiedoston, jonka nimi on pitkä
     tunnus ja pääte .pem — se on sovelluksesi salainen avain.
     Älä avaa sitä äläkä lähetä sitä kenellekään.
  8. Siirrä ladattu tiedosto kansioon  {ASETUKSET}
     (tai raahaa se hetken päästä tähän ikkunaan).
""")
    _odota_enter("Paina Enter, kun .pem-tiedosto on latautunut...")
    return _ota_avain_kayttoon(kerro_lomake=True)


def _kysy_sovellus(app_id, pem):
    """Kysy rajapinnalta, mikä sovellus tästä avaimesta ja tunnuksesta avautuu.

    Tiedostonimi ja kansio ovat arvauksia; GET /application on ainoa lähde,
    joka kertoo sovelluksen nimen, ympäristön ja tilan — ja samalla sen, että
    avain ja tunnus ovat samasta sovelluksesta.

    Palauttaa (app, virhe). app on None vain, kun rajapinta torjui parin
    (401/403): silloin tunnuksia ei pidä tallentaa lainkaan. Verkkokatko tai
    vanha rajapintaversio antaa tyhjän app:n ja virheilmoituksen — käyttöönotto
    saa silti jatkua, koska tarkistus tehdään vielä vaiheessa 2."""
    try:
        token = eb_jwt(app_id, pem.read_text(encoding="utf-8"))
        return _eb_kutsu("/application", token), ""
    except EBVirhe as e:
        if e.koodi in (401, 403):
            return None, "avain ja sovelluksen tunnus eivät ole samasta sovelluksesta"
        return {}, f"rajapinta vastasi {e.koodi}"
    except OSError as e:
        return {}, f"yhteyttä ei saatu ({e})"
    except Exception as e:
        return {}, f"avainta ei voitu käyttää ({e})"


def _hyvaksy_sovellus(app, app_id, oma):
    """Näytä, MIKÄ sovellus ollaan ottamassa käyttöön, ennen kuin tunnukset
    kirjoitetaan. Rajapinta ei kerro, kenen Enable Banking -tunnukselle
    sovellus kuuluu — sen tietää vain käyttäjä, joten se kysytään aina kun
    avain ei ole tämän asennuksen oma. Väärä sovellus paljastuisi muuten vasta
    siinä, ettei portaalin tililtä löydy sovellusta eivätkä tilit aktivoidu."""
    nimi = _kentta(app, "name") or "(nimetön)"
    ymparisto = str(_kentta(app, "environment") or "?").upper()
    print(f"\nAvain avaa sovelluksen: {nimi} ({ymparisto})")
    print(f"  sovelluksen tunnus: {app_id}")
    if _kentta(app, "active") is False:
        print("  tilejä ei ole vielä liitetty (sovellus ei ole aktiivinen)")
    paluut = [siisti(str(u)) for u in (_kentta(app, "redirect_urls", "redirectUrls") or [])]
    varoitukset = []
    if paluut and EB_TESTIPALUU not in paluut:
        varoitukset.append(f"""
⚠ Sovelluksen paluuosoite ei ole Rahaputken vaan toisen palvelun:
    {", ".join(paluut)}
  Sovellus on siis luotu jotain muuta ohjelmaa varten. Pankista palaava
  kertakäyttöinen tunnistautumiskoodi ohjautuisi sen palvelimelle.""")
    if ymparisto not in ("PRODUCTION", "?"):
        varoitukset.append(f"""
⚠ Sovellus on {ymparisto}-ympäristössä. Sandbox on kehittäjien leikkikenttä:
  sieltä saa keksittyjä mock-pankkeja ja testitilejä, ei sinun tapahtumiasi.
  Ympäristöä ei voi vaihtaa jälkikäteen — tuotantoa varten on luotava uusi
  sovellus.""")
    for varoitus in varoitukset:
        print(varoitus)
    if varoitukset:
        return _kylla("Otetaanko se silti käyttöön?", oletus=False)
    if not oma:
        print("Sen pitää olla sinun sovelluksesi, luotu sillä Enable Banking")
        print("-tunnuksella, jolla juuri kirjauduit.")
        return _kylla("Onko tämä sinun sovelluksesi?", oletus=False)
    return True


def _ota_avain_kayttoon(kerro_lomake=True):
    """Etsi ja ota käyttöön olemassa oleva .pem-avain sovelluksineen."""
    if not kerro_lomake:
        print(f"\nEtsitään avaintiedostoa kansiosta {AVAINKANSIOT_VIHJE}. Se on se "
              "\n.pem-tiedosto, jonka sait sovellusta luodessasi. Jos se on muualla, "
              "\nvoit raahata sen tähän ikkunaan.")
    pem, oma = None, False
    for _ in range(3):
        loydot = _etsi_avaimet()
        if loydot:
            print("\nLöytyi avaintiedosto:")
            for i, (polku, oma) in enumerate(loydot[:5], 1):
                lisa = "" if oma else "   (koneen yhteinen kansio — toisen asennuksen)"
                print(f"  {i}) {polku}{lisa}")
            # Enter poimii ensimmäisen vain, jos se on tämän asennuksen oma.
            oletus = "1" if loydot[0][1] else ""
            valinta = _kysy("Valitse numero, tai raahaa oikea tiedosto tähän "
                            f"ikkunaan ja paina Enter{' [1]' if oletus else ''} ", oletus)
            if not valinta:
                print("⚠ valitse numero tai raahaa tiedosto ikkunaan.")
                continue
            if valinta.isdigit() and 1 <= int(valinta) <= len(loydot[:5]):
                pem, oma = loydot[int(valinta) - 1]
            else:
                pem, oma = Path(_siivoa_polku(valinta)).expanduser(), False
        else:
            print(f"\nEn löytänyt .pem-tiedostoa kansiosta {AVAINKANSIOT_VIHJE}.")
            annettu = _siivoa_polku(_kysy("Raahaa tiedosto tähän ikkunaan ja "
                                          "paina Enter (tai Enter = etsi uudelleen): "))
            if not annettu:
                continue
            pem = Path(annettu).expanduser()
        if pem and pem.is_file():
            break
        print(f"⚠ tiedostoa ei löydy: {pem}")
        pem = None
    if not pem:
        print("Avainta ei löytynyt. Aja komento uudelleen, kun tiedosto on koneella.")
        return False
    if not UUID_KUVIO.match(pem.stem):
        print(f"\nℹ tiedoston nimi ei ole sovelluksen tunnus ({pem.name}).")
        app_id = _kysy("Kopioi sovelluksen tunnus (Application ID) portaalista tähän: ")
        if not app_id:
            return False
    else:
        app_id = pem.stem
    app, virhe = _kysy_sovellus(app_id, pem)
    if app is None:
        print(f"\n⚠ {virhe}.")
        print("  Sovelluksen tunnus löytyy portaalista sen sovelluksen kohdalta,")
        print("  jonka .pem-tiedoston valitsit. Tunnuksia ei tallennettu.")
        return False
    if virhe:
        print(f"ℹ sovellusta ei voitu tarkistaa nyt: {virhe} — jatketaan silti")
    elif not _hyvaksy_sovellus(app, app_id, oma):
        print("\nPeruttu — tunnuksia ei tallennettu. Luo oma sovellus valitsemalla")
        print("'Luo minulle uusi sovellus'.")
        return False
    pem = _talleta_avain(pem)
    env = _kirjoita_env({"EB_APP_ID": app_id, "EB_KEY_PATH": _lyhenna_polku(pem),
                         "EB_SOVELLUS_OK": app_id})
    print(f"✓ tunnukset tallennettu tiedostoon {env.parent.name}/{env.name}")
    return True


EB_HALLINTA = "https://enablebanking.com/api/applications"


def _luo_avainpari(nimi="Rahaputki"):
    """RSA-avain ja itse allekirjoitettu varmenne tällä koneella.

    Enable Bankingin selainlomake luo avaimen selaimessa ja pudottaa sen
    latauskansioon; tässä yksityisavain syntyy koneella eikä käy missään —
    rajapinnalle lähtee vain julkinen varmenne."""
    from datetime import timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    avain = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nimio = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, nimi)])
    nyt = datetime.now(timezone.utc)
    varmenne = (x509.CertificateBuilder()
                .subject_name(nimio).issuer_name(nimio)
                .public_key(avain.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(nyt - timedelta(days=1))
                .not_valid_after(nyt + timedelta(days=3650))
                .sign(avain, hashes.SHA256()))
    return (avain.private_bytes(serialization.Encoding.PEM,
                                serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode(),
            varmenne.public_bytes(serialization.Encoding.PEM).decode())


def _poimi_token(teksti):
    """Portaalin valmis komento sisältää 'Authorization: Bearer <token>'.
    Hyväksytään myös paljas token, jos käyttäjä kopioi vain sen."""
    osuma = re.search(r"Bearer\s+([A-Za-z0-9._\-]{100,})", teksti or "")
    if osuma:
        return osuma.group(1)
    ehdokas = siisti(teksti or "")
    return ehdokas if ehdokas.count(".") == 2 and len(ehdokas) > 100 else ""


def _hallintakutsu(token, runko):
    import urllib.error
    import urllib.request
    pyynto = urllib.request.Request(
        EB_HALLINTA, data=json.dumps(runko).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(pyynto, timeout=30,
                                    context=_ssl_konteksti()) as vastaus:
            return json.loads(vastaus.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            teksti = e.read().decode()[:400]
        except OSError:
            teksti = ""
        raise EBVirhe(e.code, teksti) from e
    except urllib.error.URLError as e:
        raise _verkkovirhe(e) from e


def _rekisteroi_sovellus(token, varmenne, nimi="Rahaputki", gdpr_email=""):
    """Luo tuotantosovellus hallintarajapinnan kautta.

    Paluuosoitteita pyydetään kaksi: portaalin oma sivu ja paikallinen
    kuuntelija. Jälkimmäinen on ainoa tapa päästä eroon osoiterivin
    kopioinnista jokaisen valtuutuksen yhteydessä, mutta rajapinta ei
    välttämättä hyväksy http-skeemaa — silloin se pudotetaan. Samoin
    valinnaiset kentät: ne lähetetään ensin, ja jos rajapinta ei niitä tunne,
    yritetään ilman. Rekisteröinti on kertaluontoinen, joten kannattaa
    yrittää parasta ensin ja tyytyä vähempään vasta jos on pakko."""
    perus = {"name": nimi, "certificate": varmenne, "environment": "PRODUCTION",
             "redirect_urls": [EB_TESTIPALUU]}
    laaja = dict(perus, description=EB_KUVAUS,
                 privacy_url=f"{EHDOT}/tietosuoja.md",
                 terms_url=f"{EHDOT}/kayttoehdot.md")
    if gdpr_email:
        laaja["gdpr_email"] = gdpr_email
    # Paikallista http://localhost-osoitetta ei enää yritetä rekisteröidä.
    # Enable Banking ei hyväksy http-skeemaa, joten yritys epäonnistui joka
    # kerta ja tulosti rivin, joka selitti saman asian uudelleen — kohina,
    # joka opettaa ohittamaan myös ne rivit, jotka kertovat jotain.
    yritykset = [laaja, perus]
    for i, runko in enumerate(yritykset):
        try:
            return _hallintakutsu(token, runko)
        except EBVirhe as e:
            if e.koodi not in (400, 422) or i + 1 == len(yritykset):
                raise
            print("ℹ rajapinta ei ottanut valinnaisia kenttiä vastaan — "
                  "täytä kuvaus ja URLit portaalissa myöhemmin")


def _sovellus_id(vastaus):
    """Sovelluksen tunnus voi tulla eri nimisenä kentässä; etsitään uuid."""
    if isinstance(vastaus, dict):
        for avain in ("id", "application_id", "uid", "kid", "app_id", "applicationId"):
            arvo = siisti(str(vastaus.get(avain, "")))
            if UUID_KUVIO.match(arvo):
                return arvo
    osuma = UUID_HAKU.search(json.dumps(vastaus)) if vastaus else None
    return osuma.group(0) if osuma else ""


def eb_sovellus():
    """GET /application — sovelluksen nimi, ympäristö, tila ja paluuosoitteet."""
    return _eb_kutsu("/application", eb_token())


def _kentta(data, *nimet):
    for nimi in nimet:
        if isinstance(data, dict) and data.get(nimi) not in (None, ""):
            return data[nimi]
    return None


def _velho_tarkista():
    """Vaihe 2: toimiiko avain, ja onko sovellus aktivoitu omilla tileillä."""
    print("\nVAIHE 2/4 — yhteyden ja sovelluksen tarkistus")
    try:
        app = eb_sovellus()
    except EBVirhe as e:
        print(f"⚠ Enable Banking ei hyväksynyt tunnuksia (virhe {e.koodi}).")
        if e.koodi == 404:
            print("  Vanhempi rajapintaversio ei tunne /application-kutsua — "
                  "jatketaan ilman tarkistusta.")
            return {}
        if e.koodi in (401, 403):
            print("  Yleisin syy: avaintiedosto ja sovelluksen tunnus eivät ole")
            print("  samasta sovelluksesta. Aja komento uudelleen valitsemalla")
            print("  'vaihdetaanko toiseen sovellukseen' ja valitse oikea .pem.")
        else:
            print(f"  {e.runko}")
        return None
    except (OSError, ValueError) as e:
        print(f"⚠ yhteys ei toiminut: {e}")
        return None
    except Exception as e:  # avaintiedosto voi olla rikki tai väärää tyyppiä
        print(f"⚠ avainta ei voitu käyttää: {e}")
        print("  Tarkista, että valitsit Enable Bankingin lataaman .pem-tiedoston.")
        return None
    asetukset = _eb_asetukset()
    hyvaksytty = bool(asetukset["EB_APP_ID"]) and (
        asetukset["EB_SOVELLUS_OK"] == asetukset["EB_APP_ID"])
    nimi = _kentta(app, "name") or "(nimetön)"
    ymparisto = str(_kentta(app, "environment") or "?").upper()
    aktiivinen = _kentta(app, "active")
    paluut = _kentta(app, "redirect_urls", "redirectUrls") or []
    print(f"✓ yhteys toimii — sovellus: {nimi} ({ymparisto})")
    if paluut:
        print("  paluuosoitteet: " + ", ".join(str(u) for u in paluut))
    # Vieras paluuosoite tarkoittaa, että käytössä on toisen ohjelman sovellus:
    # pankista palaava kertakäyttöinen koodi kulkisi sen palvelimen kautta.
    if not hyvaksytty and paluut and EB_TESTIPALUU not in [siisti(str(u)) for u in paluut]:
        print(f"""
⚠ SOVELLUS ON LUOTU TOISTA OHJELMAA VARTEN.

Sen paluuosoite ei ole Rahaputken {EB_TESTIPALUU}, vaan
{", ".join(str(u) for u in paluut)}. Pankista palaava tunnistautumiskoodi
ohjautuisi sinne. Lisää portaalissa tälle sovellukselle Rahaputken
paluuosoite, tai luo Rahaputkelle oma sovellus:

  {_komentorivi()} pankkihaku --uusi-sovellus
""")
        if not _kylla("Jatketaanko silti tällä sovelluksella?", oletus=False):
            return None
        _kirjoita_env({"EB_SOVELLUS_OK": asetukset["EB_APP_ID"]})
    # Ympäristöä ei voi vaihtaa jälkikäteen, joten väärä valinta portaalin
    # lomakkeella (tai vanha sandbox-sovellus) kannattaa kertoa heti eikä
    # vasta siinä, että tapahtumat ovat keksittyjä.
    if not hyvaksytty and ymparisto not in ("PRODUCTION", "?"):
        print(f"""
⚠ SOVELLUS ON {ymparisto}-YMPÄRISTÖSSÄ, EI TUOTANNOSSA.

Sandbox on kehittäjien leikkikenttä: sieltä saa keksittyjä mock-pankkeja ja
testitilejä, ei sinun tilejäsi eikä sinun tapahtumiasi. Ympäristöä ei voi
vaihtaa jälkikäteen — tarvitset uuden sovelluksen, jonka Environment on
Production:

  {_komentorivi()} pankkihaku --uusi-sovellus
""")
        if not _kylla("Jatketaanko silti tällä sovelluksella?", oletus=False):
            return None
        _kirjoita_env({"EB_SOVELLUS_OK": asetukset["EB_APP_ID"]})
    if aktiivinen is False:
        print("""
Sovellus ei ole vielä aktiivinen. Se aktivoituu, kun liität siihen omat
tilisi — henkilökäytössä tämä on ilmainen tapa saada tuotantoyhteys.

  1. Selain avautuu sovelluslistaan.
  2. Klikkaa sovelluksesi kohdalta "Activate by linking accounts"
     (tai "Link accounts").
  3. Valitse pankki ja tunnistaudu pankkitunnuksillasi.
  4. TOISTA kohdat 2–3 jokaiselle tilille ja kortille, jonka haluat mukaan —
     myös eri pankeille erikseen. Liittämättömästä tilistä ei saa
     tapahtumia myöhemminkään; rajapinta palauttaa siitä tyhjää.
""")
        _avaa_selain(EB_PORTAALI)
        _odota_enter("Paina Enter, kun tilit on liitetty...")
        try:
            app = eb_sovellus()
        except (EBVirhe, OSError, ValueError):
            pass
        if _kentta(app, "active") is False:
            print("ℹ sovellus näkyy yhä ei-aktiivisena. Voit jatkaa silti, "
                  "mutta valtuutus todennäköisesti palauttaa tyhjän tililistan.")
    return app


def _paluuosoitteet(app):
    return [siisti(str(u)) for u in (_kentta(app, "redirect_urls", "redirectUrls") or [])]


def _on_paikallinen(osoite):
    """Paikallinen kuuntelija on käytettävissä vain http-osoitteelle omalla
    koneella: https vaatisi varmenteen, jota emme voi tarjota."""
    osoite = siisti(str(osoite or "")).lower()
    return osoite.startswith("http://") and ("localhost" in osoite
                                             or "127.0.0.1" in osoite)


def _valitse_paluuosoite(app, cfg):
    """Sovellukselle rekisteröity https-paluuosoite.

    Paikallista http://localhost-osoitetta ei enää kokeilla. Se olisi paras
    ratkaisu — koodi napattaisiin selaimesta eikä käyttäjän tarvitsisi kopioida
    mitään — mutta Enable Banking ei hyväksy http-skeemaa, ja https vaatisi
    varmenteen jota emme voi tarjota. Yritys epäonnistui siis joka kerta,
    kulutti yhden rajapintakutsun ja tulosti rivin, joka selitti saman asian
    uudelleen. Osoitteet suodatetaan siksi jo tässä."""
    paluut = [u for u in _paluuosoitteet(app) if not _on_paikallinen(u)]
    nykyinen = siisti((cfg.get("pankkihaku") or {}).get("redirect_url", ""))
    if _on_paikallinen(nykyinen):
        nykyinen = ""
    if nykyinen and (not paluut or nykyinen in paluut):
        return nykyinen
    if paluut:
        return paluut[0]
    return EB_TESTIPALUU


def _odota_koodi(redirect, aikaraja=300):
    """Kuuntelee paikallista paluuosoitetta ja nappaa ?code=-arvon selaimesta,
    jottei käyttäjän tarvitse kopioida mitään."""
    import http.server
    import urllib.parse
    osat = urllib.parse.urlsplit(redirect)
    if osat.scheme != "http" or osat.hostname not in ("localhost", "127.0.0.1"):
        return ""
    saalis = {}

    class Kasittelija(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            kysely = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            saalis["code"] = (kysely.get("code") or [""])[0]
            saalis["error"] = (kysely.get("error") or [""])[0]
            onnistui = bool(saalis["code"])
            runko = ("<!doctype html><meta charset=\"utf-8\">"
                     "<body style=\"font-family:system-ui,sans-serif;padding:3em;"
                     "max-width:32em;margin:auto\">"
                     + ("<h2>Valmis ✓</h2><p>Pankki on valtuutettu."
                        if onnistui else
                        "<h2>Valtuutus keskeytyi</h2><p>Palaa Rahaputkeen ja "
                        "yritä uudelleen.")
                     + "</p><p>Voit sulkea tämän välilehden ja palata "
                       "Rahaputken ikkunaan.</p>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(runko)))
            self.end_headers()
            self.wfile.write(runko)

        def log_message(self, *a):
            pass

    portti = osat.port or 80
    try:
        palvelin = http.server.HTTPServer(("127.0.0.1", portti), Kasittelija)
    except OSError as e:
        print(f"⚠ porttia {portti} ei voitu avata ({e}) — käytetään kopiointitapaa")
        return ""
    palvelin.timeout = 1.0
    loppuu = time.time() + aikaraja
    try:
        while not saalis and time.time() < loppuu:
            palvelin.handle_request()
    except KeyboardInterrupt:
        return ""
    finally:
        palvelin.server_close()
    if saalis.get("error"):
        print(f"⚠ pankki palautti virheen: {saalis['error']}")
    return saalis.get("code", "")


def _koodi_kelpaa(syote, koodi):
    """Osoiteliitos tunnistetaan 'code=' -osasta; paljas liitos hyväksytään
    vain jos se näyttää koodilta (pitkä, yhtenäinen) eikä sekalaiselta
    leikepöydän sisällöltä."""
    if not koodi:
        return False
    return "code=" in syote or (len(koodi) >= 16 and " " not in koodi)


def _kysy_koodi(redirect):
    """Pankista palataan osoitteeseen, jonka perässä koodi on. Sivu itse voi
    näyttää tyhjältä lomakkeelta — koodi on osoiterivillä, ei sivulla."""
    print("\nKun olet tunnistautunut, selain palaa osoitteeseen")
    print(f"  {redirect}?code=…")
    print("Sivu voi näyttää tyhjältä tai oudolta — se ei haittaa. Tarvittava")
    print("koodi on selaimen OSOITERIVILLÄ. Kopioi osoiterivi kokonaan")
    print("(macOS: Cmd-L, Cmd-C — Windows: Ctrl-L, Ctrl-C).")
    leikepoyta = True
    for _ in range(3):
        vastaus = _kysy("\nPaina Enter kun olet kopioinut (luen leikepöydän), "
                        "tai liitä osoite tähän: " if leikepoyta
                        else "\nLiitä kopioitu osoite tähän: ")
        if not vastaus:
            leike = _leikepoydalta()
            if leike is None:
                leikepoyta = False
                print("⚠ leikepöytää ei saada luettua tällä koneella — "
                      "liitä osoite alle (macOS: Cmd-V, Windows: Ctrl-V "
                      "tai hiiren oikea nappi)")
                continue
            if "code=" not in leike:
                print("⚠ leikepöydällä ei ole valtuutusosoitetta — "
                      "kopioi selaimen osoiterivi ja yritä uudelleen")
                continue
            vastaus = leike
        koodi = _siivoa_koodi(vastaus)
        if _koodi_kelpaa(vastaus, koodi):
            return koodi
        print("⚠ tuo ei näytä valtuutuskoodilta — odotin osoitetta, jossa on "
              "'?code=' -osa")
    return ""


def _eb_pankit(tok, maa="FI"):
    kaikki = _eb_kutsu(f"/aspsps?country={maa}", tok).get("aspsps", [])
    nimet = {}
    for a in kaikki:
        nimet.setdefault(siisti(a.get("name", "")), a)
    return [nimet[n] for n in sorted(nimet) if n]


def _psu_tyypit(aspsp):
    """Pankki kertoo, kelpaako sille henkilö- vai yritystunnistautuminen.
    Väärä tyyppi kaatuu virheeseen 422 (WRONG_ASPSP_PROVIDED)."""
    tyypit = [siisti(str(t)).lower() for t in (aspsp.get("psu_types") or []) if siisti(str(t))]
    return tyypit or ["personal"]


def _psu_valinta(aspsp):
    """Valitse psu_type: yksikäsitteinen menee suoraan, muuten kysytään."""
    tyypit = _psu_tyypit(aspsp)
    if len(tyypit) == 1:
        if tyypit[0] != "personal":
            print(f"  ({aspsp.get('name', '')} tunnistaa vain yritystilit)")
        return tyypit[0]
    return "business" if _kylla("  Onko kyseessä yritystili?", oletus=False) else "personal"


def _valitse_pankki(pankit, hakusana=""):
    if hakusana:
        osuvat = [a for a in pankit if normalisoi(hakusana) in normalisoi(a.get("name", ""))]
        if len(osuvat) == 1:
            return osuvat[0]
        if not osuvat:
            print(f"⚠ pankkia '{hakusana}' ei löytynyt")
            osuvat = pankit
        pankit = osuvat
    print("\nPankit:")
    for i, a in enumerate(pankit, 1):
        tyypit = _psu_tyypit(a)
        merkki = "  (yritystilit)" if tyypit == ["business"] else ""
        print(f"  {i:2}) {a.get('name', '')}{merkki}")
    valinta = _kysy("Valitse numero (tai kirjoita osa pankin nimestä, "
                    "Enter = peruuta): ")
    if not valinta:
        return None
    if valinta.isdigit() and 1 <= int(valinta) <= len(pankit):
        return pankit[int(valinta) - 1]
    return _valitse_pankki(pankit, valinta)


def _ehdota_tilinimi(pankki, acc):
    """Tilin nimi ohjaa CSV-muodon, joten se kannattaa osua vakionimiin."""
    aid = acc.get("account_id") or {}
    iban = siisti(aid.get("iban") or "")
    p = normalisoi(pankki)
    if "revolut" in p:
        return "Revolut"
    if "s-pankki" in p or "s pankki" in p or "spankki" in p:
        perus, kortti = "S-Pankki", "S-Pankki kortti"
    elif p.startswith("op") or "osuuspankki" in p or "pohjola" in p:
        perus, kortti = "OP-tili", "OP-kortti"
    else:
        perus = siisti(pankki) or "Pankki"
        kortti = f"{perus} kortti"
    return perus if iban else kortti


def _on_paikanpitaja(account_id):
    """config.esimerkki.json:in mallirivi ei ole tili — sitä ei haeta eikä
    säilytetä, kun velho kirjoittaa oikeat tunnukset tilalle."""
    aid = siisti(str(account_id or "")).upper()
    return not aid or "VELHOLTA" in aid or aid.startswith("TILIN-UID")


def _viimeinen_pvm(tilinimi):
    """Katkopäiväsääntö: uusi reitti aloitetaan viimeisen tuodun päivän
    PÄÄLTÄ, ei sen jälkeen — limitys on ilmaista, aukko on äänetön."""
    paivat = [siisti(r.get("pvm", "")) for r in lue_ledger()
              if siisti(r.get("tili", "")) == tilinimi]
    return max((p for p in paivat if p), default="")


def _tunniste(acc):
    """Tilin pysyvä tunniste: IBAN, tai kortin kohdalla sen oma tunnus."""
    aid = acc.get("account_id") or {}
    return siisti(aid.get("iban") or (aid.get("other") or {}).get("identification") or "")


def _vanha_rivi(lista, tunniste, uid, nimi="", varatut=()):
    """Config-rivi, jota noudettu tili vastaa: tunniste (IBAN) ensin, sitten uid.

    Kolmantena nimi, mutta vain riveillä joilla ei ole tunnistetta. Ne on
    valtuutettu ennen kuin tunniste alettiin tallentaa, ja kun uid vaihtuu
    uusinnassa, nimi on ainoa mikä niistä on jäljellä — ilman sitä uusinta
    kirjoitti saman tilin toiseen kertaan ja vanha rivi jäi tuottamaan 401:tä
    joka haussa. Tunnisteellinen rivi ei koskaan osu nimellä: Revolutin
    taskut ovat saman nimisiä mutta eri tilejä. `varatut` on tässä ajossa jo
    käytettyjen rivien id-joukko, jottei kaksi tiliä valtaa samaa riviä."""
    def vapaat():
        return [t for t in lista if id(t) not in varatut]
    for t in vapaat():
        if tunniste and siisti(str(t.get("tunniste", ""))) == tunniste:
            return t
    for t in vapaat():
        if t.get("account_id") == uid:
            return t
    for t in vapaat():
        if nimi and not t.get("tunniste") and t.get("tili") == nimi:
            return t
    return None


def _vanhentuneet_rivit(lista, pankki, nahdyt):
    """Saman pankin rivit, jotka eivät olleet mukana juuri tehdyssä
    valtuutuksessa. Vanhat rivit (ennen tunniste-kenttää) eivät tiedä
    pankkiaan, joten ne tunnistetaan juuri tallennetun tilinimen perusteella."""
    nimet = {t.get("tili") for t in lista if t.get("account_id") in nahdyt}
    return [t for t in lista if t.get("account_id") not in nahdyt
            and (siisti(str(t.get("pankki", ""))) == siisti(pankki)
                 or (not t.get("pankki") and t.get("tili") in nimet))]


def _tallenna_tilit(cfg, pankki, tilit, istunto=None):
    """Nimeä noudetut tilit ja kirjoita ne config.jsoniin.

    Suostumus uusitaan pankeittain 90–180 päivän välein, ja tilin uid voi
    vaihtua sen mukana. Rivi tunnistetaan siksi ensisijaisesti IBANista
    (ks. _vanha_rivi): uusinta päivittää vanhan rivin sen sijaan että
    kasvattaisi listaa kuolleilla tunnuksilla."""
    ph = cfg.setdefault("pankkihaku", {})
    ph["palvelu"] = "enablebanking"
    lista = ph.setdefault("tilit", [])
    lista[:] = [t for t in lista if not _on_paikanpitaja(t.get("account_id"))]
    print(f"\nValtuutus onnistui: {len(tilit)} tiliä. Nimeä ne niin kuin haluat "
          "niiden näkyvän raportissa.")
    print("Nimet OP-tili ja S-Pankki kirjoitetaan pankin omassa CSV-muodossa; "
          "muut (Revolut, kortit) yleisessä muodossa.")
    # Käsin asetettu alkupäivä ei saa kadota, kun vanha rivi korvautuu.
    vanhat_alkaen = {t.get("tili"): t.get("alkaen") for t in lista if t.get("alkaen")}
    nahdyt, uusia, varatut = [], 0, set()
    for acc in tilit:
        uid = str(acc.get("uid", ""))
        if not uid:
            continue
        tunniste = _tunniste(acc)
        vanha = _vanha_rivi(lista, tunniste, uid, _ehdota_tilinimi(pankki, acc), varatut)
        kuvaus = siisti(" ".join(str(x) for x in [acc.get("name"), acc.get("product"),
                                                  acc.get("usage")] if x))
        ehdotus = (vanha or {}).get("tili") or _ehdota_tilinimi(pankki, acc)
        print(f"\n  tili {tunniste or uid}  {kuvaus}".rstrip())
        nimi = _kysy(f"  Nimi raportissa [{ehdotus}]: ", ehdotus)
        # Käyttäjän antama nimi voi osua vanhaan riviin, vaikka ehdotus ei osunut.
        vanha = vanha or _vanha_rivi(lista, "", "", nimi, varatut)
        rivi = {"tili": nimi, "account_id": uid, "tunniste": tunniste,
                "pankki": siisti(pankki)}
        # Voimassaolo on pankin antama, ei meidän pyyntömme: tallennetaan se
        # mitä vastauksessa lukee. Pankki voi myöntää pyydettyä lyhyemmän.
        paasy = ((istunto or {}).get("access") or {})
        paivita_pankkitila(uid, pankki=siisti(pankki), tili=nimi,
                           session_id=str((istunto or {}).get("session_id") or "") or None,
                           valtuutus_asti=str(paasy.get("valid_until") or "")[:10] or None,
                           valtuutettu=date.today().isoformat(), virhe="")
        if vanha is None:
            rivi["alkaen"] = _viimeinen_pvm(nimi) or vanhat_alkaen.get(nimi, "")
            if rivi["alkaen"]:
                print(f"  ℹ pääkirjassa on tätä nimeä viimeksi {rivi['alkaen']} — "
                      "nouto aloitetaan siitä päivästä (limitys on turvallinen)")
            lista.append(rivi)
            uusia += 1
        else:
            if vanha.get("account_id") != uid:
                print("  ↻ valtuutus uusittu — tilin tunnus päivitetty vanhalle riville")
            vanha.update(rivi)
            varatut.add(id(vanha))
        nahdyt.append(uid)
    vanhentuneet = _vanhentuneet_rivit(lista, pankki, nahdyt)
    if vanhentuneet:
        print("\nNämä saman pankin rivit eivät olleet mukana tässä valtuutuksessa:")
        for t in vanhentuneet:
            print(f"  {t.get('tili', '')}  {t.get('tunniste') or t.get('account_id')}")
        if _kylla("Poistetaanko ne? (vanhentunut tunnus tuottaa vain virheitä)"):
            poistetut = {id(t) for t in vanhentuneet}
            lista[:] = [t for t in lista if id(t) not in poistetut]
    turvakirjoita_json(CONFIG, cfg)
    print(f"\n✓ tilit tallennettu asetukset/config.json:iin "
          f"({uusia} uutta, {len(nahdyt) - uusia} päivitettyä)")


# --- valtuutuksen osat ilman dialogia -----------------------------------
# Terminaali kysyy kysymykset jonossa, selain pitää tilaa jota voi muokata.
# Kumpikin tarvitsee saman tekemisen, joten tekeminen on täällä ja kysyminen
# kutsujassa. Ilman tätä jakoa selainvelho perisi terminaalin lineaarisuuden:
# kysymys, johon on jo vastattu, ei ole enää olemassa eikä sitä voi vaihtaa.

def eb_pankkilista(maa="FI"):
    """Maan pankit valintaa varten."""
    return _eb_pankit(eb_token(), maa)


def eb_aloita_valtuutus(cfg, aspsp, psu_tyyppi, app=None):
    """Käynnistä pankin tunnistautuminen. Palauttaa (url, redirect).

    Paluuosoite valitaan samalla logiikalla kuin ennen: paikallinen ensin, ja
    jos rajapinta ei sitä hyväksy, pudotaan sovelluksen https-osoitteeseen —
    hylkäys tulee vastaan kerran eikä joka kerta."""
    import uuid
    tok = eb_token()
    maa = aspsp.get("country") or (cfg.get("pankkihaku") or {}).get("maa") or "FI"
    redirect = _valitse_paluuosoite(app, cfg)
    vaihtoehdot = [redirect]
    if _on_paikallinen(redirect):
        vaihtoehdot += [u for u in _paluuosoitteet(app)
                        if not _on_paikallinen(u)] or [EB_TESTIPALUU]
    viimeisin = None
    for i, osoite in enumerate(vaihtoehdot):
        try:
            vastaus = _eb_kutsu("/auth", tok, {
                "access": {"valid_until": (datetime.now().astimezone()
                                           + timedelta(days=90)).isoformat()},
                "aspsp": {"name": aspsp["name"], "country": maa},
                "psu_type": psu_tyyppi,
                "state": str(uuid.uuid4()),
                "redirect_url": osoite})
            ph = cfg.setdefault("pankkihaku", {})
            if ph.get("redirect_url") != osoite:
                ph["redirect_url"] = osoite
            return str(vastaus.get("url", "")), osoite
        except EBVirhe as e:
            viimeisin = e
            if e.koodi == 400 and i + 1 < len(vaihtoehdot):
                continue
            raise
    raise viimeisin


def eb_viimeistele_valtuutus(koodi):
    """Vaihda pankista palannut koodi istunnoksi. Palauttaa (istunto, tilit)."""
    istunto = _eb_kutsu("/sessions", eb_token(), {"code": _siivoa_koodi(koodi)})
    return istunto, (istunto.get("accounts") or [])


def tilien_ehdotukset(cfg, pankki, tilit):
    """Ehdotettu nimi ja tunniste jokaiselle tilille — se, mitä käyttäjältä
    kysytään. Vanha nimi voittaa ehdotuksen, jottei uusinta nimeä tilejä
    uudelleen käyttäjän selän takana."""
    lista = ((cfg.get("pankkihaku") or {}).get("tilit") or [])
    ulos = []
    for acc in tilit:
        uid = str(acc.get("uid", ""))
        if not uid:
            continue
        tunniste = _tunniste(acc)
        vanha = _vanha_rivi(lista, tunniste, uid, _ehdota_tilinimi(pankki, acc))
        ulos.append({
            "uid": uid, "tunniste": tunniste,
            "kuvaus": siisti(" ".join(str(x) for x in [acc.get("name"), acc.get("product"),
                                                       acc.get("usage")] if x)),
            "ehdotus": (vanha or {}).get("tili") or _ehdota_tilinimi(pankki, acc),
            "tuttu": vanha is not None})
    return ulos


def tallenna_tilit_nimilla(cfg, pankki, valinnat, istunto=None):
    """Kirjoita valitut tilit config.jsoniin annetuilla nimillä.

    valinnat: [{"uid", "tili", "tunniste", "mukaan"}]. Ei kysy mitään — nimet
    on jo päätetty, ja päättäminen kuuluu käyttöliittymälle."""
    ph = cfg.setdefault("pankkihaku", {})
    ph["palvelu"] = "enablebanking"
    lista = ph.setdefault("tilit", [])
    lista[:] = [t for t in lista if not _on_paikanpitaja(t.get("account_id"))]
    vanhat_alkaen = {t.get("tili"): t.get("alkaen") for t in lista if t.get("alkaen")}
    paasy = ((istunto or {}).get("access") or {})
    uusia, nahdyt, varatut = 0, [], set()
    for v in valinnat:
        uid, nimi = str(v.get("uid", "")), siisti(str(v.get("tili", "")))
        if not uid or not nimi or not v.get("mukaan", True):
            continue
        tunniste = siisti(str(v.get("tunniste", "")))
        vanha = _vanha_rivi(lista, tunniste, uid, nimi, varatut)
        rivi = {"tili": nimi, "account_id": uid, "tunniste": tunniste,
                "pankki": siisti(pankki)}
        if vanha is None:
            rivi["alkaen"] = _viimeinen_pvm(nimi) or vanhat_alkaen.get(nimi, "")
            lista.append(rivi)
            uusia += 1
        else:
            vanha.update(rivi)
            varatut.add(id(vanha))
        nahdyt.append(uid)
        paivita_pankkitila(uid, pankki=siisti(pankki), tili=nimi,
                           session_id=str((istunto or {}).get("session_id") or "") or None,
                           valtuutus_asti=str(paasy.get("valid_until") or "")[:10] or None,
                           valtuutettu=date.today().isoformat(), virhe="", virhekoodi=0)
    # Terminaali kysyy, poistetaanko saman pankin rivit jotka jäivät
    # valtuutuksesta pois; selaimessa kysymykselle ei ole paikkaa, ja rivi
    # jonka tunnus on vanhasta istunnosta tuottaa vain 401:tä joka haussa.
    # Poistetaan, ja kerrotaan vastauksessa.
    vanhentuneet = {id(t) for t in _vanhentuneet_rivit(lista, pankki, nahdyt)}
    lista[:] = [t for t in lista if id(t) not in vanhentuneet]
    turvakirjoita_json(CONFIG, cfg)
    return {"uusia": uusia, "yhteensa": len(nahdyt), "poistettuja": len(vanhentuneet)}


def eb_valtuuta(cfg, hakusana="", app=None):
    """Yhdistämisvelho: valitse pankki, tunnistaudu, tallenna tilit.
    Sandboxissa pankin nimeksi käy 'mock'."""
    import uuid
    tok = eb_token()
    if app is None:
        try:
            app = eb_sovellus()
        except (EBVirhe, OSError, ValueError):
            app = {}
    maa = siisti((cfg.get("pankkihaku") or {}).get("maa", "")) or "FI"
    pankit = _eb_pankit(tok, maa)
    if not pankit:
        print(f"⚠ maalle {maa} ei löytynyt pankkeja")
        return False
    a = _valitse_pankki(pankit, hakusana)
    if not a:
        return False
    redirect = _valitse_paluuosoite(app, cfg)
    # Paikallinen paluuosoite säästää osoiterivin kopioinnin, mutta kaikki
    # rajapinnan versiot eivät hyväksy http-skeemaa. Jos se torjutaan, ei
    # kaaduta siihen vaan pudotaan sovelluksen https-osoitteeseen — ja se
    # jää talteen, joten hylkäys tulee vastaan kerran eikä joka kerta.
    vaihtoehdot = [redirect]
    if _on_paikallinen(redirect):
        vaihtoehdot += [u for u in _paluuosoitteet(app)
                        if not _on_paikallinen(u)] or [EB_TESTIPALUU]
    ph = cfg.setdefault("pankkihaku", {})
    vastaus = None
    for i, redirect in enumerate(vaihtoehdot):
        try:
            vastaus = _eb_kutsu("/auth", tok, {
                "access": {"valid_until": (datetime.now().astimezone()
                                           + timedelta(days=90)).isoformat()},
                "aspsp": {"name": a["name"], "country": a.get("country", maa)},
                "psu_type": _psu_valinta(a),
                "state": str(uuid.uuid4()),
                "redirect_url": redirect})
            break
        except EBVirhe as e:
            if e.koodi == 400 and i + 1 < len(vaihtoehdot):
                print(f"ℹ paluuosoitetta {redirect} ei hyväksytty — "
                      f"käytetään osoitetta {vaihtoehdot[i + 1]}")
                continue
            vastaus = e
            break
    if isinstance(vastaus, EBVirhe):
        e = vastaus
        if e.koodi == 422 and "ASPSP" in str(e.runko).upper():
            print(f"⚠ Enable Banking ei hyväksynyt pankkivalintaa (422): {e.runko}")
            print(f"  Pankki: {a.get('name', '')} ({a.get('country', maa)}), "
                  f"tunnistautumistyypit: {', '.join(_psu_tyypit(a))}")
            print("  Yleisin syy on väärä tilityyppi (henkilö vs. yritys). "
                  "Yritä uudelleen ja vastaa tilityyppikysymykseen toisin.")
            return False
        if e.koodi == 400:
            print(f"⚠ Enable Banking hylkäsi valtuutuspyynnön (400): {e.runko}")
            print(f"  Käytetty paluuosoite: {redirect}")
            print("  Osoitteen pitää olla täsmälleen sama kuin sovelluksesi")
            print("  'Allowed redirect URLs' -listalla portaalissa. Lisää se")
            print(f"  sinne ({EB_PORTAALI}) tai vaihda osoite config.jsonista:")
            print('    "pankkihaku": { "redirect_url": "https://..." }')
            return False
        raise e
    if ph.get("redirect_url") != redirect:
        ph["redirect_url"] = redirect
    url = str(vastaus.get("url", ""))
    print(f"\nTunnistaudu pankkiisi selaimessa. Jos selain ei avaudu, "
          f"kopioi osoite:\n  {url}")
    _avaa_selain(url)
    # Paikallinen kuuntelija toimii vain http-paluuosoitteella, jota Enable
    # Banking ei hyväksy. Ehto on siis käytännössä aina epätosi — mutta se on
    # rehellisempi kuin kuuntelijan käynnistäminen osoitteelle, joka osoittaa
    # jonnekin muualle kuin tälle koneelle.
    koodi = _odota_koodi(redirect) if _on_paikallinen(redirect) else ""
    if koodi:
        print("✓ paluu napattu automaattisesti")
    else:
        koodi = _kysy_koodi(redirect)
    if not koodi:
        print("⚠ valtuutus keskeytyi")
        return False
    istunto = _eb_kutsu("/sessions", tok, {"code": koodi})
    tilit = istunto.get("accounts") or []
    if not tilit:
        print("⚠ istunto syntyi, mutta siinä ei ole yhtään tiliä.")
        print("  Tuotantosovelluksessa tämä tarkoittaa lähes aina, ettei tiliä")
        print("  ole liitetty sovellukseen. Käy portaalissa klikkaamassa")
        print(f"  'Link accounts' ja liitä kyseinen tili: {EB_PORTAALI}")
        return False
    _tallenna_tilit(cfg, a.get("name", ""), tilit, istunto)
    return True


def eb_yhdista(nimi, cfg):
    """Vanha `hae --yhdista PANKKI` -sisäänkäynti samaan velhoon."""
    eb_valtuuta(cfg, nimi)


def cmd_pankkihaku(args):
    """Yksi komento, joka vie käyttöönoton alusta loppuun."""
    cfg = lue_config()
    print("""
Rahaputken automaattinen pankkihaku
===================================
Tämän jälkeen tapahtumat tulevat pankista suoraan koneellesi ilman
CSV-vientejä. Käyttöönotto on neljä vaihetta ja vie noin 15 minuuttia.
Voit keskeyttää milloin tahansa (Ctrl-C) ja jatkaa myöhemmin samasta
komennosta — tehty ei katoa.""")
    if not _varmista_kirjastot():
        return
    if not _velho_tunnukset(pakota=getattr(args, "uusi_sovellus", False)):
        return
    app = _velho_tarkista()
    if app is None:
        return
    print("""
VAIHE 3/4 — pankkien valtuutus

Kyllä, pankki valitaan ja tunnistaudutaan toistamiseen. Vaiheet tekevät eri
asian, ja Enable Banking vaatii molemmat:

  vaihe 2 (portaalissa)  kertoo MITÄ TILEJÄ sovellus ylipäätään saa koskea
  vaihe 3 (tässä)        antaa sille LUVAN HAKEA niiltä tapahtumia

Liittäminen ei siis valtuuta hakua eikä valtuutus liitä tiliä. Tämä koskee
ilmaista, omiin tileihin rajattua tuotantosovellusta; rajoituksen poisto
vaatisi sopimuksen ja yritystaustojen tarkistuksen Enable Bankingin kanssa.

Valtuutus on voimassa pankista riippuen 90–180 päivää, ja vain se uusitaan
jatkossa — vaihetta 2 ei tarvitse toistaa.""")
    yhdistetty = False
    while True:
        try:
            yhdistetty = eb_valtuuta(cfg, "", app) or yhdistetty
        except EBVirhe as e:
            print(f"⚠ valtuutus epäonnistui ({e.koodi}): {e.runko}")
        except (OSError, ValueError) as e:
            print(f"⚠ valtuutus epäonnistui: {e}")
        except Exception as e:
            print(f"⚠ valtuutus epäonnistui odottamattomaan virheeseen: {e}")
        if not _kylla("\nYhdistetäänkö vielä toinen pankki?", oletus=False):
            break
    if not yhdistetty:
        print("\nYhtään tiliä ei tallennettu. Voit jatkaa myöhemmin komennolla:")
        print(f"  {_komentorivi()} pankkihaku")
        return
    print("""
VAIHE 4/4 — valmista

Jatkossa riittää yksi komento (tai Pankkihaku-käynnistimen kaksoisklikkaus):
tapahtumat noudetaan, luokitellaan ja raportti avautuu.""")
    if _kylla("Haetaanko tapahtumat heti ja avataan raportti?"):
        args.palvelu = "enablebanking"
        args.ei_velhoa = True
        cmd_hae(args)
        cmd_aja(args)



def nouda_tapahtumat(palvelu, account_id, cfg, paivia=89, tili_alkaen=""):
    if palvelu == "mock":
        polku = LEDGER.parent / "mock_pankki" / f"{account_id}.json"
        if polku.exists():
            with open(polku, encoding="utf-8") as f:
                return json.load(f)
        # Sisäänrakennettu demo: päivätty ennen config:n 'alkaen'-rajaa,
        # joten aja näyttää koko putken kirjaamatta riviäkään pääkirjaan.
        return {"transactions": {"booked": [
            {"bookingDate": "2025-07-10", "transactionAmount": {"amount": "-12.34", "currency": "EUR"},
             "creditorName": "DEMO KAUPPA", "remittanceInformationUnstructured": "kuivaharjoittelu"},
            {"bookingDate": "2025-07-11", "transactionAmount": {"amount": "-3.21", "currency": "EUR"},
             "creditorName": "DEMO KAHVILA", "remittanceInformationUnstructured": "kuivaharjoittelu"}]}}
    if palvelu == "gocardless":
        return gc_nouda(account_id, cfg)
    if palvelu == "enablebanking":
        return eb_nouda(account_id, cfg, paivia, tili_alkaen)
    raise ValueError(f"tuntematon palvelu '{palvelu}'")


def gc_riveiksi(data):
    """PSD2-muotoiset tapahtumat -> {pvm, summa, saaja, selite} pankin etumerkein."""
    ulos = []
    for tx in (data.get("transactions", {}).get("booked", []) or []):
        try:
            pvm = date.fromisoformat(str(tx.get("bookingDate") or tx.get("valueDate")))
            summa = round(float(tx.get("transactionAmount", {}).get("amount")), 2)
        except (TypeError, ValueError):
            continue
        saaja = siisti((tx.get("creditorName") if summa < 0 else tx.get("debtorName")) or
                       tx.get("creditorName") or tx.get("debtorName") or "")
        osat = [tx.get("remittanceInformationUnstructured", ""),
                " ".join(tx.get("remittanceInformationUnstructuredArray", []) or []),
                tx.get("additionalInformation", ""),
                tx.get("proprietaryBankTransactionCode", "")]
        selite = siisti(" ".join(str(x) for x in osat if x))
        if not saaja:
            saaja = selite[:40]
        ulos.append({"pvm": pvm, "summa": summa, "saaja": saaja, "selite": selite})
    return ulos


def kirjoita_pankkicsv(tili, rivit, polku):
    """Kirjoittaa noudetut tapahtumat CSV:ksi, jonka aja-putki lukee samoilla
    lähdemäärittelyillä kuin verkkopankista viedyt tiedostot.

    OP ja S-Pankki kirjoitetaan pankin omassa muodossa, jossa on viestikenttä.
    Revolut ja kortit käyttävät yleistä muotoa (Ostopäivä;Summa;Ostopaikka;
    Selite;Tili): Revolutin oma vientimuoto ei kanna viestiä lainkaan, ja
    juuri viestissä on usein ainoa tieto vastapuolesta."""
    puskuri = io.StringIO()
    w = csv.writer(puskuri, delimiter=";")
    if tili == "S-Pankki":
        w.writerow(["Kirjauspäivä", "Summa", "Saajan nimi", "Maksaja", "Viesti",
                    "Saajan tilinumero"])
        for r in rivit:
            w.writerow([r["pvm"].strftime("%d.%m.%Y"),
                        f"{r['summa']:.2f}".replace(".", ","),
                        r["saaja"], "", r["selite"], ""])
    elif tili == "OP-tili":
        w.writerow(["Kirjauspäivä", "Määrä EUROA", "Saaja/Maksaja", "Selitys", "Viesti",
                    "Saajan tilinumero ja pankin BIC"])
        for r in rivit:
            w.writerow([r["pvm"].strftime("%d.%m.%Y"),
                        f"{r['summa']:.2f}".replace(".", ","),
                        r["saaja"], r["selite"], "", ""])
    else:
        # Kortit, Revolut ja muut tilit: kortti_pdf-muoto, jossa on oma
        # Selite-sarake ja Tili-sarake kantaa tilin nimen pääkirjaan asti
        # (sama muoto kuin laskusta_csv kirjoittaa).
        #
        # Revolutin oma vientimuoto oli tässä aiemmin, mutta siinä ei ole
        # viestikenttää lainkaan: pankin remittance_information — usein
        # ainoa tieto vastapuolesta — katosi kokonaan matkalla pääkirjaan.
        w.writerow(["Ostopäivä", "Summa", "Ostopaikka", "Selite", "Tili"])
        for r in rivit:
            w.writerow([r["pvm"].isoformat(), f"{r['summa']:.2f}",
                        r["saaja"], r["selite"], tili])
    turvakirjoita(polku, puskuri.getvalue())


def _hae_saldo(aid, tili, raaka=False):
    """Saldo talteen. Kutsutaan vain kun käyttäjä on pyytänyt täsmäytystä.

    Palauttaa "" onnistuessaan ja virheen kuvauksen muuten. Kutsujan on
    kerrottava epäonnistuminen eteenpäin: vanha saldo jää tallessa, ja jos sen
    näyttäisi tuoreena, täsmäytys valehtelisi juuri siinä kohdassa jossa sen
    pitäisi olla luotettavin."""
    try:
        vastaus = eb_saldot(aid)
    except EBVirhe as e:
        if e.koodi == 429:
            viesti = ("pankin päivittäinen hakuraja tuli vastaan — "
                      "saldo yritetään myöhemmin uudelleen")
        else:
            viesti = f"pankki vastasi {e.koodi}"
        print(f"  ℹ {tili}: saldoa ei saatu — {viesti}")
        return viesti
    except (OSError, ValueError) as e:
        print(f"  ℹ {tili}: saldoa ei saatu — {e}")
        return str(e)
    if raaka:
        try:
            kansio = DATA / "raaka"
            kansio.mkdir(parents=True, exist_ok=True)
            turvakirjoita_json(kansio / f"saldot_{tili.replace(' ', '_')}_"
                                        f"{date.today().isoformat()}.json", vastaus)
        except (OSError, RuntimeError):
            pass
    poimittu = _poimi_saldo(vastaus)
    if not poimittu:
        print(f"  ℹ {tili}: saldovastauksesta ei löytynyt saldoa lainkaan")
        return "pankki ei palauttanut saldoa"
    paivita_pankkitila(aid, saldo_haettu=datetime.now().isoformat(timespec="seconds"),
                       **poimittu)
    tyyppi = poimittu["saldo_tyyppi"]
    lisa = "" if tyyppi.startswith(("ITBD", "CLBD")) else "  (sisältää varaukset)"
    print(f"  · {tili}: saldo {fmt_eur(poimittu['saldo'])} "
          f"{poimittu['saldo_valuutta']} ({tyyppi}){lisa}")
    return ""


def cmd_hae(args):
    cfg = lue_config()
    ph = cfg.get("pankkihaku") or {}
    palvelu = getattr(args, "palvelu", None) or ph.get("palvelu", "mock")
    if getattr(args, "istunto", None):
        try:
            eb_istunto(args.istunto)
        except (OSError, ValueError) as e:
            print(f"⚠ istunnon luku epäonnistui — {e}")
        return
    if getattr(args, "yhdista", None):
        try:
            eb_yhdista(args.yhdista, cfg)
        except (OSError, ValueError) as e:
            print(f"⚠ yhdistäminen epäonnistui — {e}")
        return
    # Mallipohjan pankkihaku-lohko näyttää asetetulta, vaikka mitään ei ole
    # vielä tehty. Käyttöönotto on tehty vasta kun on oikeita tilejä JA avain.
    tilit = [t for t in (ph.get("tilit") or []) if not _on_paikanpitaja(t.get("account_id"))]
    tunnukset = bool(_eb_asetukset()["EB_APP_ID"]) if palvelu == "enablebanking" else True
    nimenomaan_mock = "mock" in (getattr(args, "palvelu", None), ph.get("palvelu"))
    if not nimenomaan_mock and (not tilit or not tunnukset):
        # Kaksoisklikkaajan reitti velhoon: käyttöönottoa ei tarvitse tietää
        # erilliseksi komennoksi, se tarjotaan siinä missä sitä kaivataan.
        if not getattr(args, "ei_velhoa", False) and sys.stdin.isatty():
            print("Automaattista pankkihakua ei ole vielä otettu käyttöön.")
            if _kylla("Otetaanko se käyttöön nyt? (ohjattu, noin 15 min)"):
                args.ei_velhoa = True
                return cmd_pankkihaku(args)
        palvelu = "mock"
        print("Automaattista pankkihakua ei ole otettu käyttöön — "
              "alla on kuivaharjoittelu.")
        print(f"Ota se käyttöön ohjatusti: {_komentorivi()} pankkihaku\n")
    tilit = tilit or [{"tili": "OP-tili", "account_id": "mock-op"},
                      {"tili": "S-Pankki", "account_id": "mock-s"},
                      {"tili": "Revolut", "account_id": "mock-rev"}]
    INBOX.mkdir(exist_ok=True)
    yhteensa = 0
    varaukset = {}
    # Saman nimiset tilit (esim. Revolutin monta taskua) kirjoitetaan samaan
    # tiedostoon: yksi tiedosto per tilinimi, ei päällekirjoitusta.
    kertyma = {}
    for t in tilit:
        tili, aid = t.get("tili", ""), t.get("account_id", "")
        if _on_paikanpitaja(aid):
            print(f"· {tili}: mallipohjan paikanpitäjä, ohitetaan "
                  f"(oikea tunnus tulee komennosta '{_komentorivi()} pankkihaku')")
            continue
        try:
            data = nouda_tapahtumat(palvelu, aid, cfg, getattr(args, "paivia", None) or 89,
                                    t.get("alkaen", ""))
        except NotImplementedError as e:
            print(f"⚠ {tili}: {e}")
            continue
        except (OSError, ValueError) as e:
            koodi = getattr(e, "koodi", 0)
            paivita_pankkitila(aid, virhe=str(e)[:200], virhekoodi=koodi,
                               virhe_pvm=date.today().isoformat())
            print(f"⚠ {tili}: nouto epäonnistui — {e}")
            if koodi in (401, 403):
                print("  Valtuutus on todennäköisesti vanhentunut. Uusi se: "
                      f"{_komentorivi()} pankkihaku (tai raportin Pankkiyhteys-nappi).")
            continue
        if getattr(args, "raaka", False):
            raakakansio = DATA / "raaka"
            raakakansio.mkdir(parents=True, exist_ok=True)
            # Tilin tunnus mukaan nimeen: saman nimiset tilit (esim. Revolutin
            # taskut) eivät saa kirjoittaa toistensa raakadumppia yli.
            # Alkuosa on luettava, tiiviste erottaa samalta näyttävät uid:t
            # toisistaan (uid-tasku-eur / uid-tasku-sek).
            tunnus = (re.sub(r"[^A-Za-z0-9]", "", str(aid))[:8]
                      + hashlib.sha1(str(aid).encode()).hexdigest()[:4])
            rpolku = (raakakansio / f"raaka_{palvelu}_{tili.replace(' ', '_')}_"
                      f"{tunnus}_{date.today().isoformat()}.json")
            with open(rpolku, "w", encoding="utf-8") as rf:
                json.dump(data, rf, ensure_ascii=False, indent=2)
            n = len((data or {}).get("transactions", []) or [])
            print(f"  \u2699 {tili}: raaka \u2192 data/raaka/{rpolku.name} ({n} objektia)")
        paivita_pankkitila(aid, haettu=date.today().isoformat(), virhe="",
                           virhekoodi=0, tili=tili)
        if palvelu == "enablebanking" and getattr(args, "saldot", False):
            _hae_saldo(aid, tili, getattr(args, "raaka", False))
        ohitetut = Counter()
        tilin_varaukset = []
        rivit = (eb_riveiksi(data, ohitetut, tilin_varaukset)
                 if palvelu == "enablebanking" else gc_riveiksi(data))
        varaukset.setdefault(tili, []).extend(tilin_varaukset)
        for laji, teksti in (("varaus", "odottavaa veloitusta (näkyvät raportissa "
                                        "varauksina, tarkentuvat kun pankki kirjaa ne)"),
                             ("kirjautumaton", "vielä kirjautumatonta (tulevat mukaan "
                                               "seuraavassa haussa)"),
                             ("nollasumma", "rauennutta 0,00 € varausta"),
                             ("toisto", "pankin kahdesti lähettämää tapahtumaa "
                                        "(sama tunniste, otettu kerran)"),
                             ("muu_valuutta", "muun valuutan kuin euron tapahtumaa "
                                              "— summat luetaan sellaisenaan, tarkista"),
                             ("tulkitsematon", "tapahtumaa joita ei voitu tulkita")):
            if ohitetut.get(laji):
                print(f"  ℹ {tili}: {ohitetut[laji]} {teksti}")
        if not rivit:
            print(f"· {tili}: ei tapahtumia")
            continue
        kertyma.setdefault(tili, []).extend(rivit)
        print(f"✓ {tili}: {len(rivit)} tapahtumaa")
        yhteensa += len(rivit)
    for tili, rivit in kertyma.items():
        polku = INBOX / f"hae_{palvelu}_{tili.replace(' ', '_')}_{date.today().isoformat()}.csv"
        kirjoita_pankkicsv(tili, sorted(rivit, key=lambda r: r["pvm"]), polku)
        print(f"  → inbox/{polku.name} ({len(rivit)} riviä)")
    if varaukset:
        kirjoita_varaukset(varaukset)
    if yhteensa:
        print("\nSeuraavaksi: python3 kirjanpito.py aja   (dedupe ohittaa jo tuodut)")


def kirjoita_varaukset(tilikohtaiset):
    """Varaukset elävät pääkirjan ulkopuolella siihen asti, että aja poimii ne.
    Tiedosto kirjoitetaan aina kokonaan uusiksi: haku on tuorein totuus."""
    DATA.mkdir(exist_ok=True)
    ulos = {"haettu": date.today().isoformat(), "tilit": {}}
    for tili, rivit in tilikohtaiset.items():
        ulos["tilit"][tili] = [{"pvm": r["pvm"].isoformat(), "summa": round(r["summa"], 2),
                                "saaja": r["saaja"], "selite": r["selite"],
                                "laji": r.get("laji", "")} for r in rivit]
    turvakirjoita_json(VARAUKSET, ulos)


def lue_varaukset():
    """Palauttaa (tilit, vanhentunut). Vanhentunut = haku on liian vanha, jolloin
    varauksiin ei voi luottaa eikä niitä pidetä yllä."""
    if not VARAUKSET.exists():
        return {}, False
    try:
        with open(VARAUKSET, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}, False
    haettu = siisti(str(data.get("haettu", "")))
    vanhentunut = True
    try:
        vanhentunut = (date.today() - date.fromisoformat(haettu)).days > VARAUS_VANHENEE_PV
    except ValueError:
        pass
    return (data.get("tilit") or {}), vanhentunut


def poista_varaukset(ledger):
    """Varausrivit pois ennen tuontia: muuten sama tapahtuma kirjautuneena
    törmäisi omaan varaukseensa dedupessa eikä päätyisi pääkirjaan."""
    poistettavat = {id(r) for r in ledger if r.get("tila") == VARAUS}
    if poistettavat:
        ledger[:] = [r for r in ledger if id(r) not in poistettavat]
    return len(poistettavat)


def tasmaa_varaukset(ledger, saannot, cfg):
    """Lisää tuoreet varausrivit pääkirjaan.

    Varaus on määritelmällisesti väliaikainen: summa, päivä ja saajan nimi
    voivat vielä muuttua, ja koko veloitus voi raueta. Siksi niitä ei
    yritetä tunnistaa yksitellen — jokainen haku kertoo, mitkä varaukset ovat
    juuri nyt voimassa, ja loput poistetaan. Kirjautuessaan tapahtuma tulee
    normaalina rivinä inboxin kautta.
    """
    tilit, vanhentunut = lue_varaukset()
    if vanhentunut:
        if tilit:
            print(f"ℹ varaustieto on yli {VARAUS_VANHENEE_PV} vrk vanhaa — "
                  "varaukset jätetään pois. Tuoreet saat komennolla 'hae'.")
        return 0
    lisatyt = 0
    for tili, rivit in tilit.items():
        for jarjestys, r in enumerate(rivit, 1):
            try:
                summa = round(float(r["summa"]), 2)
            except (TypeError, ValueError):
                continue
            pvm = siisti(str(r.get("pvm", "")))
            av = avain(tili, pvm, summa, r.get("saaja", ""))
            tulos = luokittele({"saaja": r.get("saaja", ""), "selite": r.get("selite", ""),
                                "summa": summa}, saannot, cfg.get("omat_ibanit", []))
            kategoria, peruste = tulos
            kategoria, _, tarkenne = kategoria.partition(":")
            ledger.append({
                "id": tee_id(av + "#varaus", jarjestys),
                "pvm": pvm, "tili": tili, "summa": f"{summa:.2f}",
                "saaja": r.get("saaja", ""), "selite": r.get("selite", ""),
                "kategoria": kategoria, "tarkenne": tarkenne.strip().lower(),
                "peruste": peruste, "lahde": VARAUKSET.name, "tila": VARAUS})
            lisatyt += 1
    return lisatyt


def _rivin_viite(r):
    """Pankin tapahtumatunniste selitteen lopusta (eb_riveiksi kirjoittaa sen
    muodossa "viite X"), tai tyhjä. OP:n korttitapahtumissa sitä ei ole."""
    _, erotin, viite = str(r.get("selite", "") or "").rpartition("viite ")
    return siisti(viite) if erotin else ""


def _vapaa_id(av, varatut):
    """Ensimmäinen vapaa tunniste avaimelle. Järjestysnumero ei voi olla pelkkä
    rivien määrä: jos välistä on poistettu rivi, sama tunniste tulisi kahdesti."""
    n = 1
    while tee_id(av, n) in varatut:
        n += 1
    rid = tee_id(av, n)
    varatut.add(rid)
    return rid


def erottele_uudet(rivit, kirjatut):
    """Mitkä yhden tiedoston saman avaimen riveistä ovat uusia?

    rivit: tiedoston rivit, joilla on sama tili, päivä, summa ja saaja.
    kirjatut: vastaavien jo kirjattujen rivien viitteet (tyhjä = ei viitettä).
    Palauttaa (uudet, epaillyt).

    Uusia on korkeintaan se määrä, joka ylittää jo kirjatut. Viite ratkaisee,
    *mitkä* niistä ovat uusia: kaksi eri ihmistä voi maksaa MobilePaylla saman
    summan samana päivänä, ja ilman viitettä kirjattaisiin helposti väärä
    maksaja toiseen kertaan. Määrä on silti kattona, koska CSV-tiliotteelta
    tuodulla rivillä ei ole viitettä, johon pankkihaun riviä voisi verrata.

    Kun viitettä ei ole ja jo kirjatun rivin rinnalle ilmestyy toinen
    samanlainen, tieto ei riitä: OP lähettää välillä saman korttioston
    kahdesti, mutta kaksi samanhintaista kahvia on yhtä mahdollinen. Silloin
    ei arvata vaan kysytään käyttäjältä."""
    if not kirjatut:
        return list(rivit), []
    lisaa = len(rivit) - len(kirjatut)
    if lisaa <= 0:
        return [], []
    tutut = Counter(v for v in kirjatut if v)
    uusi_viite, epaselvat = [], []
    for r in rivit:
        viite = _rivin_viite(r)
        if viite and tutut[viite] > 0:
            tutut[viite] -= 1
        elif viite and viite not in kirjatut:
            uusi_viite.append(r)
        else:
            epaselvat.append(r)
    uudet = uusi_viite[:lisaa]
    return uudet, epaselvat[:lisaa - len(uudet)]


def lue_epaillyt():
    """{"avoimet": [rivi, ...], "ohitetut": {avain: määrä}}"""
    data = {}
    if EPAILLYT.exists():
        try:
            with open(EPAILLYT, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
    if not isinstance(data, dict):
        data = {}
    return {"avoimet": list(data.get("avoimet") or []),
            "ohitetut": dict(data.get("ohitetut") or {})}


def ratkaise_epailty(tunnus, lisaa):
    """Käyttäjän vastaus epäiltyyn riviin: lisätään pääkirjaan tai ohitetaan.
    Ohitus muistetaan, jotta seuraava haku ei kysy samaa uudelleen.
    Palauttaa virhetekstin tai tyhjän."""
    ep = lue_epaillyt()
    rivi = next((x for x in ep["avoimet"] if x.get("tunnus") == tunnus), None)
    if rivi is None:
        return "riviä ei löydy — lataa sivu uudelleen"
    av = avain(rivi["tili"], rivi["pvm"], float(rivi["summa"]), rivi["saaja"])
    if lisaa:
        cfg = lue_config()
        ledger = lue_ledger()
        kategoria, peruste = luokittele(dict(rivi, summa=float(rivi["summa"])),
                                        lue_saannot(), cfg.get("omat_ibanit", []))
        kategoria, _, tarkenne = kategoria.partition(":")
        ledger.append({"id": _vapaa_id(av, {r["id"] for r in ledger}),
                       "pvm": rivi["pvm"], "tili": rivi["tili"],
                       "summa": rivi["summa"], "saaja": rivi["saaja"],
                       "selite": rivi["selite"], "kategoria": kategoria,
                       "tarkenne": tarkenne.strip().lower(), "peruste": peruste,
                       "lahde": rivi["lahde"]})
        kirjoita_ledger(ledger)
        kirjoita_tarkistettavat(ledger)
    else:
        ep["ohitetut"][av] = int(ep["ohitetut"].get(av, 0)) + 1
    ep["avoimet"] = [x for x in ep["avoimet"] if x.get("tunnus") != tunnus]
    turvakirjoita_json(EPAILLYT, ep)
    _raportti_vanheni()
    return ""


def epaillyt_html():
    """Raportin yläreunan kysymys epäillyistä riveistä. Napit tulevat näkyviin
    vasta selaa-tilassa: levyllä oleva raportti ei voi tallentaa vastausta."""
    avoimet = lue_epaillyt()["avoimet"]
    if not avoimet:
        return ""
    e = html.escape
    rivit = "".join(
        f'<li>{e(x["pvm"])} · {e(x["saaja"])} · {e(x["summa"].replace(".", ","))} € '
        f'({e(x["tili"])}) '
        f'<button hidden class="epnappi" data-tunnus="{e(x["tunnus"])}" '
        f'data-lisaa="">Sama ostos, ohita</button> '
        f'<button hidden class="epnappi" data-tunnus="{e(x["tunnus"])}" '
        f'data-lisaa="1">Eri ostos, lisää</button></li>' for x in avoimet)
    return ('<div class="huomio">⚠ Pankki lähetti nämä toiseen kertaan. Ostitko '
            'saman summan kahdesti vai onko kyse samasta ostoksesta? Rivejä ei ole '
            f'lisätty kirjanpitoon.<ul>{rivit}</ul></div>')


def cmd_aja(args):
    cfg = lue_config()
    saannot = lue_saannot()
    ledger = lue_ledger()
    vanhat_varaukset = poista_varaukset(ledger)
    # Jo kirjattujen rivien viitteet avaimittain; tämän ajon aiemmista
    # tiedostoista lisätyt tulevat mukaan sitä mukaa.
    kirjatut = defaultdict(list)
    for r in ledger:
        kirjatut[avain(r["tili"], r["pvm"], float(r["summa"]),
                       r["saaja"])].append(_rivin_viite(r))
    varatut_idt = {r["id"] for r in ledger}
    epaillyt = lue_epaillyt()
    epailty_nyt = {}

    INBOX.mkdir(exist_ok=True)
    ARKISTO.mkdir(exist_ok=True)
    tiedostot = sorted(p for p in INBOX.iterdir() if p.is_file()
                       and p.suffix.lower() in (".csv", ".txt") and p.name != "LUE.txt")
    if not tiedostot:
        print(f"inbox/ on tyhjä — vie tiliotteet CSV:nä kansioon {INBOX}")
        if not ledger:
            print("Pääkirja on vielä tyhjä, joten raporttia ei ole mistä rakentaa.\n"
                  "Vie tiliotteet inbox-kansioon ja aja uudelleen.")
            return
    alkaen = siisti(cfg.get("alkaen", ""))
    uudet, tarkistettavia, varoitukset = [], 0, []
    for polku in tiedostot:
        try:
            nimi, rivit, var = parsi_tiedosto(polku, cfg)
        except ValueError as e:
            print(f"⚠ {e}")
            continue
        varoitukset += var
        ryhmat = defaultdict(list)
        lisatty = rajattu = 0
        for r in rivit:
            if alkaen and r["pvm"].isoformat() < alkaen:
                rajattu += 1
                continue
            ryhmat[avain(r["tili"], r["pvm"].isoformat(), r["summa"],
                         r["saaja"])].append(r)
        for av, ryhma in ryhmat.items():
            # sama tapahtuma voi esiintyä aidosti monta kertaa samana päivänä:
            # tuodaan vain se määrä, joka ylittää jo kirjatut
            lisattavat, epaselvat = erottele_uudet(ryhma, kirjatut[av])
            epaselvat = epaselvat[int(epaillyt["ohitetut"].get(av, 0)):]
            if len(epaselvat) > len(epailty_nyt.get(av, [])):
                epailty_nyt[av] = [
                    {"tunnus": tee_id(av + "#epailty", n), "pvm": r["pvm"].isoformat(),
                     "tili": r["tili"], "summa": f"{r['summa']:.2f}", "saaja": r["saaja"],
                     "selite": r["selite"], "lahde": polku.name}
                    for n, r in enumerate(epaselvat, 1)]
            for r in lisattavat:
                kategoria, peruste = luokittele(r, saannot, cfg.get("omat_ibanit", []))
                kategoria, _, tarkenne = kategoria.partition(":")
                tarkenne = tarkenne.strip().lower()
                if kategoria == "TARKISTA":
                    tarkistettavia += 1
                uudet.append({
                    "id": _vapaa_id(av, varatut_idt),
                    "pvm": r["pvm"].isoformat(),
                    "tili": r["tili"],
                    "summa": f"{r['summa']:.2f}",
                    "saaja": r["saaja"],
                    "selite": r["selite"],
                    "kategoria": kategoria,
                    "tarkenne": tarkenne,
                    "peruste": peruste,
                    "lahde": polku.name,
                })
                kirjatut[av].append(_rivin_viite(r))
                lisatty += 1
        raja_info = f" · {rajattu} ennen {alkaen} jätetty pois" if rajattu else ""
        print(f"✓ {polku.name} [{nimi}]: {lisatty} uutta / {len(rivit)} riviä{raja_info}")
        shutil.move(str(polku), ARKISTO / f"{date.today().isoformat()}_{polku.name}")

    for v in varoitukset:
        print(f"⚠ {v}")
    ledger += uudet
    if alkaen:
        vanhoja = [r for r in ledger if r["pvm"] < alkaen]
        if vanhoja and getattr(args, "siivoa_alkaen", False):
            ledger[:] = [r for r in ledger if r["pvm"] >= alkaen]
            print(f"Poistettu pääkirjasta {len(vanhoja)} riviä ennen {alkaen} "
                  f"(varmuuskopio kansiossa data/varmuuskopiot).")
        elif vanhoja:
            print(f"⚠ Pääkirjassa on {len(vanhoja)} riviä ennen alkupäivää {alkaen} — "
                  f"säilytetty koskematta. Poisto vaatii: python3 kirjanpito.py aja --siivoa-alkaen")
    n_rev = _korjaa_revolut_selitteet(ledger)
    if n_rev:
        m_u, _ = uudelleenluokittele_saantorivit(ledger, cfg)
        print(f"Korjattu Revolut-selitteet {n_rev} riviltä; {m_u} luokiteltu uudelleen.")
    n_per = taydenna_perusteet(ledger, cfg)
    if n_per:
        print(f"Täydennetty luokitteluperuste {n_per} vanhalle riville.")
    if epailty_nyt:
        # Aiemmin kysytyt säilyvät; samasta avaimesta pidetään tuorein kysymys.
        tuoreet = {x["tunnus"] for rr in epailty_nyt.values() for x in rr}
        epaillyt["avoimet"] = ([x for x in epaillyt["avoimet"]
                                if x.get("tunnus") not in tuoreet]
                               + [x for rr in epailty_nyt.values() for x in rr])
        turvakirjoita_json(EPAILLYT, epaillyt)
        print(f"⚠ {len(tuoreet)} riviä näyttää pankin toistamalta eikä niitä lisätty — "
              "vastaa raportin yläreunassa, onko kyse samasta ostoksesta.")
    n_var = tasmaa_varaukset(ledger, saannot, cfg)
    if n_var or vanhat_varaukset:
        print(f"Odottavia veloituksia {n_var} (edellisestä ajosta poistettu "
              f"{vanhat_varaukset}).")
    kirjoita_ledger(ledger)
    kirjoita_tarkistettavat(ledger)
    rakenna_raportit(ledger, cfg, kk=13)
    print(f"\nPääkirjassa {len(ledger)} tapahtumaa, uusia {len(uudet)}.")
    avoimia = sum(1 for r in ledger if r["kategoria"] == "TARKISTA")
    if avoimia:
        print(f"→ {avoimia} riviä odottaa luokittelua: täytä {TARKISTETTAVAT.relative_to(DATAJUURI)} ja aja 'opi'.")
    print(f"→ Raportti: {(RAPORTIT / 'raportti.html').relative_to(DATAJUURI)}")


def kirjoita_tarkistettavat(ledger):
    RAPORTIT.mkdir(exist_ok=True)
    # Varaukset ovat väliaikaisia: niiden luokittelu menisi hukkaan seuraavassa
    # haussa, joten niitä ei pyydetä käyttäjältä.
    rivit = [r for r in ledger if r["kategoria"] == "TARKISTA" and r.get("tila") != VARAUS]
    with open(TARKISTETTAVAT, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "pvm", "tili", "summa", "saaja", "selite", "kategoria", "saanto"])
        for r in sorted(rivit, key=lambda x: x["pvm"], reverse=True):
            w.writerow([r["id"], r["pvm"], r["tili"], r["summa"], r["saaja"], r["selite"], "", ""])


def cmd_opi(args):
    cfg = lue_config()
    kategoriat = set(cfg["kategoriat"])
    if not TARKISTETTAVAT.exists():
        print("Ei tarkistettavat.csv-tiedostoa — aja ensin 'aja'.")
        return
    ledger = lue_ledger()
    idx = {r["id"]: r for r in ledger}
    paivitetty, uusia_saantoja, virheet = 0, 0, []
    kat_haku = {k.lower(): k for k in kategoriat}
    teksti_t, _ = lue_teksti(TARKISTETTAVAT)
    t_rivit = teksti_t.splitlines()
    erotin_t = ";" if (t_rivit and t_rivit[0].count(";") >= t_rivit[0].count(",")) else ","
    taytettyja = 0
    for rivi in csv.DictReader(t_rivit, delimiter=erotin_t):
            raaka_kat = siisti(rivi.get("kategoria", ""))
            if not raaka_kat:
                continue
            taytettyja += 1
            # "Pääkategoria;tarkenne" tai "Pääkategoria:tarkenne" -> kaksi tasoa
            for erotin in (";", ":"):
                if erotin in raaka_kat:
                    paa, tarkenne = (osa.strip() for osa in raaka_kat.split(erotin, 1))
                    break
            else:
                paa, tarkenne = raaka_kat, ""
            kat = kat_haku.get(paa.lower())
            if not kat:
                virheet.append(f"tuntematon kategoria '{paa}' (rivi {rivi['id']}) — lisää config.json:iin tai korjaa")
                continue
            if rivi["id"] in idx:
                idx[rivi["id"]]["kategoria"] = kat
                idx[rivi["id"]]["tarkenne"] = tarkenne.lower()
                idx[rivi["id"]]["peruste"] = "käsin"
                paivitetty += 1
            malli = normalisoi(rivi.get("saanto", ""))
            if malli:
                if lisaa_saanto(malli, kat + (f":{tarkenne.lower()}" if tarkenne else "")):
                    uusia_saantoja += 1
    # uudet säännöt kiinni myös muihin vielä avoimiin riveihin
    saannot = lue_saannot()
    for r in ledger:
        if r["kategoria"] == "TARKISTA":
            uusi, per = luokittele({"saaja": r["saaja"], "selite": r["selite"], "iban": "",
                                    "summa": float(r["summa"])},
                                   saannot, cfg.get("omat_ibanit", []))
            if uusi != "TARKISTA":
                r["kategoria"], _, r["tarkenne"] = uusi.partition(":")
                r["tarkenne"] = r["tarkenne"].strip().lower()
                r["peruste"] = per
                paivitetty += 1
    if getattr(args, "oletus", None):
        kat = siisti(args.oletus)
        if kat not in kategoriat:
            print(f"⚠ tuntematon oletuskategoria '{kat}' — ei niputettu")
        else:
            n = sum(1 for r in ledger if r["kategoria"] == "TARKISTA")
            for r in ledger:
                if r["kategoria"] == "TARKISTA":
                    r["kategoria"] = kat
                    r["peruste"] = "oletus"
            print(f"Niputettu {n} jäljellä ollutta riviä kategoriaan {kat}.")
    # raportin tiedostotilassa lataamat muutokset (myös Downloads-kansiosta)
    kat_haku2 = {k.lower(): k for k in kategoriat}
    for kansio in (RAPORTIT, DATAJUURI, Path.home() / "Downloads"):
        try:
            loydot = sorted(kansio.glob("muutokset*.csv"))
        except OSError:
            continue
        for polku_m in loydot:
            if ".kasitelty" in polku_m.name:
                continue
            teksti_m, _ = lue_teksti(polku_m)
            n_m, n_s = 0, 0
            for rivi in csv.DictReader(teksti_m.splitlines(), delimiter=";"):
                kat = kat_haku2.get(siisti(rivi.get("kategoria", "")).lower())
                if not kat and siisti(rivi.get("toiminto", "")).lower() != "poista":
                    continue
                tarkenne = siisti(rivi.get("tarkenne", ""))
                malli = normalisoi(rivi.get("malli", ""))
                rid = siisti(rivi.get("id", ""))
                toiminto = siisti(rivi.get("toiminto", "")).lower()
                if toiminto == "poista" and malli:
                    n_s += poista_saanto(malli, siisti(rivi.get("kategoria", "")))
                    print(f"  − sääntö poistettu: {malli}")
                elif rid and rid in idx:
                    idx[rid]["kategoria"] = kat
                    idx[rid]["tarkenne"] = tarkenne.lower()
                    idx[rid]["peruste"] = "käsin"
                    n_m += 1
                elif malli:
                    if lisaa_saanto(malli, kat + (f":{tarkenne.lower()}" if tarkenne else "")):
                        n_s += 1
            paivitetty += n_m
            uusia_saantoja += n_s
            uusi_nimi = polku_m.with_name(polku_m.stem + ".kasitelty.csv")
            try:
                os.replace(polku_m, uusi_nimi)
            except OSError:
                pass
            print(f"✓ {polku_m} luettu: {n_m} riviä, {n_s} sääntöä (→ {uusi_nimi.name})")
    n_rev = _korjaa_revolut_selitteet(ledger)
    if uusia_saantoja or n_rev:
        m_u, m_a = uudelleenluokittele_saantorivit(ledger, cfg)
        paivitetty += m_u
        if m_u:
            print(f"Sääntö-/selitemuutosten myötä {m_u} riviä luokiteltu uudelleen ({m_a} palasi avoimeksi).")
    taydenna_perusteet(ledger, cfg)
    kirjoita_ledger(ledger)
    kirjoita_tarkistettavat(ledger)
    rakenna_raportit(ledger, cfg, kk=13)
    for v in virheet:
        print(f"⚠ {v}")
    if taytettyja == 0:
        print("Huom: tarkistettavat.csv:ssä ei ollut yhtään täytettyä kategoria-solua — "
              "jos juuri täytit sen, varmista että tallensit muutokset (kansioon raportit/).")
    print(f"Päivitetty {paivitetty} riviä, lisätty {uusia_saantoja} uutta sääntöä.")
    avoimia = sum(1 for r in ledger if r["kategoria"] == "TARKISTA")
    print(f"Luokittelematta enää {avoimia} riviä." if avoimia else "Kaikki luokiteltu. ✓")


def _liukuva3(arvot):
    """Jälkijättöinen 3 kk liukuva keskiarvo; kaksi ensimmäistä pistettä None."""
    return [None if i < 2 else (arvot[i] + arvot[i - 1] + arvot[i - 2]) / 3
            for i in range(len(arvot))]


def _trendi3(arvot):
    """(viim. 3 kk ka) - (edeltävän 3 kk ka), tai None jos dataa alle 6 kk."""
    if len(arvot) < 6:
        return None
    return sum(arvot[-3:]) / 3 - sum(arvot[-6:-3]) / 3


def _spark(arvot):
    """Pieni inline-käyrä: kk-pylväät + 3 kk liukuvan keskiarvon viiva."""
    if not arvot or max(abs(a) for a in arvot) == 0:
        return ""
    W, H, POHJA = 150, 34, 30
    lev = W / len(arvot)
    maksimi = max(abs(a) for a in arvot)
    osat = []
    for i, a in enumerate(arvot):
        h = max(a, 0) / maksimi * (POHJA - 3)
        osat.append(f'<rect x="{i * lev + lev * 0.15:.1f}" y="{POHJA - h:.1f}" '
                    f'width="{lev * 0.7:.1f}" height="{h:.1f}" fill="#d8cfc0"/>')
    pisteet = " ".join(f"{i * lev + lev / 2:.1f},{POHJA - max(v, 0) / maksimi * (POHJA - 3):.1f}"
                       for i, v in enumerate(_liukuva3(arvot)) if v is not None)
    if pisteet:
        osat.append(f'<polyline points="{pisteet}" fill="none" stroke="#26241f" stroke-width="1.6"/>')
    return f'<svg viewBox="0 0 {W} {H}">' + "".join(osat) + "</svg>"


def _korjaa_revolut_selitteet(ledger):
    """Poista jäsentimen aiemmin lisäämä 'Revolut '-etuliite selitteistä —
    se sai revolut→Siirto-säännön nielemään kaiken Revolut-kulutuksen."""
    n = 0
    for r in ledger:
        if r.get("tili") == "Revolut" and r.get("selite", "").startswith("Revolut "):
            r["selite"] = r["selite"][len("Revolut "):]
            n += 1
    return n


def taydenna_perusteet(ledger, cfg):
    """Päättele peruste riveille, joilta se puuttuu: jos nykyiset säännöt
    tuottaisivat saman luokan, merkitään säännöllä tehdyksi; muuten käsin."""
    saannot = lue_saannot()
    n = 0
    for r in ledger:
        if r.get("peruste") or r["kategoria"] == "TARKISTA":
            continue
        u, per = luokittele({"saaja": r["saaja"], "selite": r["selite"], "iban": "",
                             "summa": float(r["summa"])}, saannot, cfg.get("omat_ibanit", []))
        paa, _, tark = u.partition(":")
        if paa == r["kategoria"] and (not tark or tark.strip().lower() == r.get("tarkenne", "")):
            r["peruste"] = per
        else:
            r["peruste"] = "käsin"
        n += 1
    return n


def sovella_avoimiin(ledger, cfg):
    """Luokittele TARKISTA-rivit uudelleen nykyisillä säännöillä. Palauttaa määrän."""
    saannot = lue_saannot()
    n = 0
    for r in ledger:
        if r["kategoria"] == "TARKISTA":
            u, per = luokittele({"saaja": r["saaja"], "selite": r["selite"], "iban": "",
                                 "summa": float(r["summa"])}, saannot, cfg.get("omat_ibanit", []))
            if u != "TARKISTA":
                r["kategoria"], _, r["tarkenne"] = u.partition(":")
                r["tarkenne"] = r["tarkenne"].strip().lower()
                r["peruste"] = per
                n += 1
    return n


def _saanto_tuple(malli, kategoria, ehto=""):
    m = normalisoi(malli)
    if m.startswith("re:"):
        return ("re", re.compile(m[3:], re.IGNORECASE), kategoria, ehto, m)
    return ("osa", m, kategoria, ehto, m)


def laske_osumat(ledger, malli, ehto=""):
    """Montako riviä malli matchaa tässä muodossaan (+ enintään 3 esimerkkiä)."""
    t = _saanto_tuple(malli, "x", ehto)
    osuu, esim = 0, []
    for r in ledger:
        teksti = normalisoi(f"{r['saaja']} {r['selite']}")
        osuiko = t[1].search(teksti) if t[0] == "re" else (t[1] in teksti)
        if osuiko and _ehto_ok(t[3], float(r["summa"])):
            osuu += 1
            if len(esim) < 3:
                esim.append((r["saaja"] or r["selite"])[:30])
    return osuu, esim


def saanto_vaikutus(ledger, cfg, malli, kategoria_full, ehto="", poistaen=None):
    """Esikatselu uudelle säännölle: mihin osuisi, mikä muuttuisi, mitkä vanhat
    säännöt estävät sen vaikutuksen. poistaen = säännöt, jotka simuloidaan
    poistetuiksi ennen uuden lisäystä. Ei kirjoita mitään."""
    poistaen = poistaen or []

    def _pois(t):
        for p in poistaen:
            if (normalisoi(p.get("malli", "")) == t[4]
                    and (not siisti(p.get("kategoria", ""))
                         or siisti(p.get("kategoria", "")).lower() == t[2].lower())):
                return True
        return False

    pohja = [t for t in lue_saannot() if not _pois(t)]
    t0 = _saanto_tuple(malli, kategoria_full, ehto)
    testi = (t0[0], t0[1], t0[2], t0[3], "__uusi__")  # tunnistelippu simulaatioon
    kohta = _sijoituskohta([t[4] for t in pohja], malli)
    saannot = (pohja + [testi]) if kohta is None else (pohja[:kohta] + [testi] + pohja[kohta:])
    kat_haku = {t[4]: t[2] for t in reversed(pohja)}
    osuu = muuttuu = avoimia = suojattu = kasin_voisi = 0
    esim_laskuri = Counter()
    kasin_esim = []
    estajat = Counter()
    for r in ledger:
        teksti = normalisoi(f"{r['saaja']} {r['selite']}")
        osuiko = testi[1].search(teksti) if testi[0] == "re" else (testi[1] in teksti)
        if osuiko and ehto:
            try:
                osuiko = _ehto_ok(ehto, float(r["summa"]))
            except (TypeError, ValueError):
                pass
        if not osuiko:
            continue
        osuu += 1
        per = r.get("peruste", "")
        u, p2 = luokittele({"saaja": r["saaja"], "selite": r["selite"], "iban": "",
                            "summa": float(r["summa"])}, saannot, cfg.get("omat_ibanit", []))
        paa, _, tark = u.partition(":")
        tark = tark.strip().lower()
        if per in ("käsin", "oletus", "oma tili"):
            suojattu += 1
            if (per != "oma tili" and p2 == "sääntö: __uusi__"
                    and (paa != r["kategoria"] or tark != r.get("tarkenne", ""))):
                kasin_voisi += 1
                if len(kasin_esim) < 3:
                    kasin_esim.append(f"{(r['saaja'] or r['selite'])[:28]}: {r['kategoria']} → "
                                      f"{paa}{(':' + tark) if tark else ''}")
            continue
        if paa != r["kategoria"] or tark != r.get("tarkenne", ""):
            muuttuu += 1
            if r["kategoria"] == "TARKISTA":
                avoimia += 1
            if p2.startswith("sääntö: ") and p2 != "sääntö: __uusi__":
                estajat[p2[len("sääntö: "):]] += 1
            esim = (f"{(r['saaja'] or r['selite'])[:30]}: {r['kategoria']} → "
                    f"{paa}{(':' + tark) if tark else ''}")
            esim_laskuri[esim] += 1
        elif p2.startswith("sääntö: ") and p2 != "sääntö: __uusi__":
            estajat[p2[len("sääntö: "):]] += 1
    est_lista = [{"malli": m, "kategoria": kat_haku.get(m, ""), "rivit": n}
                 for m, n in estajat.most_common(6)]
    esimerkit = [(e if n == 1 else f"{e} (×{n})")
                 for e, n in esim_laskuri.most_common(4)]
    return {"osuu": osuu, "muuttuu": muuttuu, "avoimia": avoimia,
            "suojattu": suojattu, "esimerkit": esimerkit, "estajat": est_lista,
            "kasin_voisi": kasin_voisi, "kasin_esim": kasin_esim}


def uudelleenluokittele_saantorivit(ledger, cfg, vain_peruste=None, pakota_saannolle=None):
    """Aja säännöt uudelleen sääntöperusteisille ja avoimille riveille.
    Käsin-, oletus- ja oma tili -rivejä ei kosketa. vain_peruste rajaa
    poistetun säännön riveihin. Palauttaa (muuttui, avoimeksi)."""
    saannot = lue_saannot()
    muuttui = avoimeksi = 0
    for r in ledger:
        per = r.get("peruste", "")
        kasin_tila = per in ("käsin", "oletus")
        if vain_peruste is not None:
            if per != vain_peruste:
                continue
        elif per == "oma tili" or (kasin_tila and not pakota_saannolle):
            continue
        u, p2 = luokittele({"saaja": r["saaja"], "selite": r["selite"], "iban": "",
                            "summa": float(r["summa"])}, saannot, cfg.get("omat_ibanit", []))
        if kasin_tila and vain_peruste is None and p2 != f"sääntö: {pakota_saannolle}":
            continue  # käsin siirtyy vain jos JUURI uusi sääntö voittaa
        paa, _, tark = u.partition(":")
        tark = tark.strip().lower()
        if paa == r["kategoria"] and tark == r.get("tarkenne", ""):
            if u != "TARKISTA":
                r["peruste"] = p2  # sama luokka, mahdollisesti eri sääntö
            continue
        r["kategoria"], r["tarkenne"], r["peruste"] = paa, tark, (p2 if paa != "TARKISTA" else "")
        muuttui += 1
        if paa == "TARKISTA":
            avoimeksi += 1
    return muuttui, avoimeksi


def lue_kertyvat():
    """Kertyvät erät budjetti.csv:stä: vuosilaskut, matkat, isot hankinnat.

    Sarakkeet: kategoria;kk_raami;tavoite;erapaiva;kertynyt. Rivi on kertyvä
    erä silloin kun sillä on tavoite. Kuukausiraami jää tyhjäksi, koska erä ei
    ole kuukausikulu vaan kertyy kohti kertasummaa:

        Autovakuutus;;969;2027-04-01;240

    Raha ei liiku minnekään — tämä on korvamerkintä, ja kertynyt-sarake on
    käsin ylläpidetty. Jos pidät summan omalla tilillä tai pocketissa, kirjaa
    sen saldo siihen.

    Erillinen nimi on tarkoituksella: varaus (lue_varaukset) on pankin
    odottava veloitus, joka on jo tapahtunut mutta ei vielä kirjautunut.
    Kertyvä erä on päinvastainen — tulevaa menoa varten sivuun pantava summa,
    jota mikään pankki ei tiedä."""
    ulos = []
    if not BUDJETTI.exists():
        return ulos
    teksti, _ = lue_teksti(BUDJETTI)
    for rivi in csv.DictReader(teksti.splitlines(), delimiter=";"):
        nimi = siisti(str(rivi.get("kategoria", "") or ""))
        try:
            tavoite = parsi_summa(siisti(str(rivi.get("tavoite", "") or "")))
        except ValueError:
            continue
        if not nimi or tavoite <= 0:
            continue
        try:
            kertynyt = parsi_summa(siisti(str(rivi.get("kertynyt", "") or "0")))
        except ValueError:
            kertynyt = 0.0
        ulos.append({"nimi": nimi, "tavoite": tavoite, "kertynyt": max(0.0, kertynyt),
                     "erapaiva": siisti(str(rivi.get("erapaiva", "") or ""))})
    return ulos


def kertyva_laske(k, tanaan=None):
    """Erän tila: paljonko puuttuu, montako kuukautta eräpäivään ja mikä on
    kuukausisiirto, jolla tavoite ehtii täyttyä."""
    tanaan = tanaan or date.today()
    puuttuu = max(0.0, k["tavoite"] - k["kertynyt"])
    kk, erap = None, None
    if k.get("erapaiva"):
        try:
            erap = date.fromisoformat(k["erapaiva"])
            kk = (erap.year - tanaan.year) * 12 + (erap.month - tanaan.month)
        except ValueError:
            erap = None
    kk_jaljella = max(1, kk) if kk is not None else None
    return {"puuttuu": puuttuu, "kk_jaljella": kk_jaljella,
            "per_kk": puuttuu / kk_jaljella if kk_jaljella else None,
            "osuus": (k["kertynyt"] / k["tavoite"]) if k["tavoite"] else 0.0,
            "erap": erap, "myohassa": kk is not None and kk < 0}


def lue_budjetti(kuu=None):
    """Kuukausiraamit budjetti.csv:stä.

    Rivi, jolla on kuukausi-sarake täytettynä, on sen yhden kuukauden oma
    raami ja voittaa perusraamin. Näin poikkeuskuukausi (muutto, remontti,
    pitkä reissu) ei jää pysyväksi normaaliksi — perusraami on edelleen
    tiedostossa siinä missä ennenkin."""
    raamit, poikkeus = {}, {}
    for rivi in _budjetti_rivit()[1]:
        arvo = siisti(str(rivi.get("kk_raami", "") or ""))
        if not arvo:
            continue
        rivin_kuu = siisti(str(rivi.get("kuukausi", "") or ""))
        if rivin_kuu and rivin_kuu != kuu:
            continue
        try:
            summa = parsi_summa(arvo)
        except ValueError:
            continue
        (poikkeus if rivin_kuu else raamit)[siisti(str(rivi.get("kategoria", "")))] = summa
    raamit.update(poikkeus)
    return raamit


def raamipoikkeukset(kuu):
    """Kategoriat, joille on annettu juuri tälle kuukaudelle oma raami."""
    ulos = set()
    for rivi in _budjetti_rivit()[1]:
        if (siisti(str(rivi.get("kuukausi", "") or "")) == kuu
                and siisti(str(rivi.get("kk_raami", "") or ""))):
            ulos.add(siisti(str(rivi.get("kategoria", ""))))
    return ulos


def _budjetti_rivit(polku=None):
    """(sarakkeet, rivit) budjetti.csv:stä. Sarakkeet säilytetään sellaisenaan,
    jotta käsin lisätty sisältö ei katoa kirjoituksessa."""
    polku = polku or BUDJETTI
    kentat = ["kategoria", "kk_raami", "kuukausi"]
    if not polku.exists():
        return kentat, []
    teksti, _ = lue_teksti(polku)
    lukija = csv.DictReader(teksti.splitlines(), delimiter=";")
    rivit = list(lukija)
    for k in (lukija.fieldnames or []):
        if k and k not in kentat:
            kentat.append(k)
    return kentat, rivit


def _budjetti_talleta(kentat, rivit, polku=None):
    puskuri = io.StringIO()
    w = csv.DictWriter(puskuri, fieldnames=kentat, delimiter=";",
                       extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    for r in rivit:
        w.writerow({k: (r.get(k) or "") for k in kentat})
    turvakirjoita(polku or BUDJETTI, puskuri.getvalue())


def aseta_raami(kategoria, summa, kuu=None):
    """Asettaa kategorian raamin — joko pysyvästi tai yhdelle kuukaudelle.

    Kuukausiraami menee omalle rivilleen kuukausi-sarakkeen kanssa, jotta
    perusraami säilyy koskemattomana ja poikkeus näkyy tiedostossa sinä mitä
    se on."""
    kentat, rivit = _budjetti_rivit()
    kuu = siisti(str(kuu or ""))
    # Desimaalipilkku, koska tiedostoa luetaan suomalaisittain: piste
    # tulkittaisiin tuhaterottimeksi ja 1200.5 muuttuisi 12005:ksi.
    arvo = "" if summa is None else f"{summa:g}".replace(".", ",")
    for r in rivit:
        if (siisti(str(r.get("kategoria", "") or "")) == kategoria
                and siisti(str(r.get("kuukausi", "") or "")) == kuu):
            r["kk_raami"] = arvo
            break
    else:
        rivit.append(dict({k: "" for k in kentat}, kategoria=kategoria,
                          kk_raami=arvo, kuukausi=kuu))
    _budjetti_talleta(kentat, rivit)


def poista_raami(kategoria, kuu=None):
    """Poistaa raamin. Ilman kuukautta katoaa koko kategoria budjetista
    (myös kuukausipoikkeukset); kuukauden kanssa vain sen kuun poikkeus.

    Rivi, jolla on kertyvän erän tietoja, jää tiedostoon pelkkä raami
    tyhjennettynä — muuten vuosilaskun korvamerkintä lähtisi mukana."""
    kentat, rivit = _budjetti_rivit()
    kuu = siisti(str(kuu or ""))
    jaa = []
    for r in rivit:
        rivin_kuu = siisti(str(r.get("kuukausi", "") or ""))
        if siisti(str(r.get("kategoria", "") or "")) != kategoria:
            jaa.append(r)
        elif kuu and rivin_kuu != kuu:
            jaa.append(r)        # eri kuukausi tai perusraami: ei kosketa
        elif rivin_kuu:
            pass                 # poikkeusrivi katoaa
        elif any(siisti(str(r.get(k, "") or ""))
                 for k in ("tavoite", "erapaiva", "kertynyt")):
            r["kk_raami"] = ""   # kertyvä erä jää, pelkkä raami lähtee
            jaa.append(r)
    _budjetti_talleta(kentat, jaa)


def koosta(ledger, cfg):
    """Palauttaa (kuukaudet, taulu[kategoria][kk], tulot[kk], menot[kk])."""
    tyypit = cfg["kategoriat"]
    taulu = defaultdict(lambda: defaultdict(float))
    tulot, menot = defaultdict(float), defaultdict(float)
    for r in ledger:
        kk = r["pvm"][:7]
        kat = r["kategoria"]
        summa = float(r["summa"])
        tyyppi = tyypit.get(kat, "meno")
        if tyyppi == "pois":
            continue
        if tyyppi == "tulo":
            taulu[kat][kk] += summa
            tulot[kk] += summa
        else:
            taulu[kat][kk] += -summa  # menot positiivisina
            menot[kk] += -summa
    kuukaudet = sorted(set(list(tulot) + list(menot)))
    return kuukaudet, taulu, tulot, menot


def _oly_polku():
    uusi = LEDGER.parent / "yhteistalous.json"
    vanha = LEDGER.parent / "olympos.json"
    if vanha.exists() and not uusi.exists():
        try:
            vanha.rename(uusi)
        except OSError:
            return vanha
    return uusi


def lue_olympos():
    pohja = {"jasenet": [{"nimi": "Jäsen 1", "haku": []},
                         {"nimi": "Jäsen 2", "haku": []}],
             "pankkiiri": "Jäsen 1",
             "kategoria": "Yhteistalous",
             "viikkojako": ["ruokaboksi"],
             "palautustarkenteet": ["palautus", "yhteiskulupalautus"],
             "tasattu": "",
             "kaudet": [],
             "hyvitykset": [], "lasna": {}, "kirjaukset": []}
    p = _oly_polku()
    if not p.exists():
        return pohja
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return pohja
    for k, v in pohja.items():
        data.setdefault(k, v)
    return data


def kirjoita_olympos(data):
    varmuuskopioi(_oly_polku())
    turvakirjoita_json(_oly_polku(), data)


def _kirjaus_id(k):
    """Käsin lisätyn kirjauksen pysyvä tunniste. Vanhoilla kirjauksilla ei ole
    id-kenttää, joten se johdetaan sisällöstä — sama arvo joka ajolla."""
    if k.get("id"):
        return str(k["id"])
    return "kirjaus:" + hashlib.sha1(
        f"{k.get('pvm', '')}|{k.get('kuvaus', '')}|{k.get('summa', '')}|"
        f"{k.get('maksaja', '')}".encode("utf-8")).hexdigest()[:12]


def kausi_alku_nayton(raja):
    """Näytettävä alkupäivä rajapyykistä.

    Sisäisesti kauden alku on rajapyykki: mukaan tulevat sitä *seuraavat*
    päivät, jotta edellisen laskun viimeinen päivä ei tule kahteen kertaan.
    Käyttäjälle näytetään ja käyttäjältä kysytään ensimmäinen kauteen kuuluva
    päivä — lasku päättyi 20.7., joten seuraava kausi alkaa 21.7.

    Rajapyykki on tarkoituksella se päivä, jona edellinen kausi tasattiin:
    juuri sinä päivänä kirjautuvat jäsenten maksut kuuluvat edelliselle
    laskulle, eivät alkavalle kaudelle."""
    try:
        return (date.fromisoformat(str(raja)) + timedelta(days=1)).isoformat()
    except (ValueError, TypeError):
        return str(raja)


def kausi_alku_rajaksi(nayton):
    """Käänteinen: käyttäjän antama ensimmäinen päivä → rajapyykki."""
    try:
        return (date.fromisoformat(str(nayton)) - timedelta(days=1)).isoformat()
    except (ValueError, TypeError):
        return str(nayton)


def sentteihin(netto):
    """Saldot senteiksi niin, että ne summautuvat nollaan.

    Erikseen pyöristetyt saldot eivät summaudu: -714,085 näkyy -714,09:nä ja
    kaksi 357,0425:tä 357,04:nä, ja taulukko on sentin pielessä. Sama
    pyöristys tehdään kerran täällä ja sitä käyttävät sekä tasausmaksut että
    saldotaulukot, jotta taulukon luku on täsmälleen se jonka joku maksaa.
    Pyöristysjäännös (korkeintaan muutama sentti) annetaan suurimman
    saatavan kantajalle: maksajien ohjeet pysyvät siisteinä ja saaja kirjaa
    sentin suuntaan tai toiseen."""
    sentit = {nm: int(round(float(v) * 100)) for nm, v in netto.items()}
    ero = sum(sentit.values())
    if ero and sentit:
        kantaja = min(sentit, key=lambda nm: (sentit[nm], nm))
        sentit[kantaja] -= ero
    return sentit


def tasausmaksut(netto, kynnys=0.005):
    """Vähin määrä siirtoja, joilla saldot menevät nollaan.

    Aiemmin kaikki kierrätettiin pankkiirin kautta: velalliset maksoivat
    hänelle ja hän maksoi eteenpäin. Sama raha liikkui kahdesti ja
    pankkiirin tilillä makasi turhaan muiden rahaa. Nyt suurin velallinen
    maksaa suoraan suurimmalle saatavalle, ja niin edelleen — siirtoja
    tulee korkeintaan yksi vähemmän kuin jäseniä, eikä kenenkään tarvitse
    olla välikätenä.

    Lasketaan sentteinä. Jos jokainen siirto pyöristetään erikseen, kaksi
    357,04 €:n maksua tuottaa 714,08 € saajalle, jonka saldo näyttää 714,09 €
    — eikä sentin heittoa voi maksaa kenellekään. Siksi saldot pyöristetään
    ensin senteiksi niin, että ne summautuvat nollaan, ja siirrot jaetaan
    kokonaislukuina: maksajien summat ovat täsmälleen se, mitä saaja saa.

    netto: {jäsen: euroa}, positiivinen = maksaa, negatiivinen = saa.
    Palauttaa listan (maksaja, saaja, summa)."""
    sentit = sentteihin(netto)
    raja = max(1, int(round(kynnys * 100)))
    velalliset = sorted(((nm, v) for nm, v in sentit.items() if v >= raja),
                        key=lambda x: (-x[1], x[0]))
    saatavat = sorted(((nm, -v) for nm, v in sentit.items() if v <= -raja),
                      key=lambda x: (-x[1], x[0]))
    maksut, i, j = [], 0, 0
    while i < len(velalliset) and j < len(saatavat):
        vn, va = velalliset[i]
        sn, sa = saatavat[j]
        maara = min(va, sa)
        if maara > 0:
            maksut.append((vn, sn, maara / 100))
        velalliset[i] = (vn, va - maara)
        saatavat[j] = (sn, sa - maara)
        if velalliset[i][1] <= 0:
            i += 1
        if saatavat[j][1] <= 0:
            j += 1
    return maksut


def oly_netto(L):
    """Jäsenten kokonaissaldot: avoin kausi plus aiemmilta laskuilta maksamatta.
    Positiivinen = maksaa muille, negatiivinen = saa muilta."""
    netto = {nm: L["velka"].get(nm, 0.0) for nm in L["nimet"]}
    vanhat = {}
    for kt in L["kaudet"]:
        for nm, jaljella in kt.get("jaljella", {}).items():
            if jaljella > 0.005:
                vanhat[nm] = vanhat.get(nm, 0.0) + jaljella
    yht = sum(vanhat.values())
    for nm in netto:
        netto[nm] += vanhat.get(nm, 0.0)
    # Sama saatava vastakkaismerkkisenä pankkiirille: hän on maksanut ne kulut,
    # joista muut ovat vielä velkaa, joten summan on mentävä nollaan.
    if L["pankkiiri"] in netto:
        netto[L["pankkiiri"]] -= yht
    return netto, vanhat


def oly_siirrot(L):
    """Kuka maksaa kenelle: kauden siirrot ja aiempien laskujen avoin osa.

    Kauden saldot tasataan keskenään (tasausmaksut), ja aiemmilta laskuilta
    avoinna oleva lisätään erikseen siirtona pankkiirille — se on laskutettu
    hänelle, ja juuri sitä maksujen täsmäytys odottaa. Jos kausi ja vanhat
    laskut yhdistettäisiin yhdeksi nettolaskelmaksi, vanha saatava voisi
    ohjautua toiselle jäsenelle, pankkiiri ei näkisi sitä koskaan ja lasku
    jäisi kirjanpidossa ikuisesti avoimeksi.

    Palauttaa listan (maksaja, saaja, summa, josta aiemmilta laskuilta)."""
    pankkiiri = L["pankkiiri"]
    _, vanhat = oly_netto(L)
    siirrot = [[m, sa, summa, 0.0] for m, sa, summa in tasausmaksut(L["velka"])]
    for nm, v in sorted(vanhat.items()):
        if v <= 0.005 or nm == pankkiiri:
            continue
        for rivi in siirrot:
            if rivi[0] == nm and rivi[1] == pankkiiri:
                rivi[2] = round(rivi[2] + v, 2)
                rivi[3] = v
                break
        else:
            siirrot.append([nm, pankkiiri, round(v, 2), v])
    return [tuple(r) for r in siirrot]


def kauden_alkupaiva(kausi):
    """Kauteen merkitty alkupäivä — se, joka lukee lähetetyssä laskussa.

    Ennen alkupäivän tallentamista suljetut kaudet laskutettiin rajapyykki
    alkupäivänä näkyvissä, joten niillä näytetään edelleen se: jo lähetetyn
    laskun otsikkoa ei kirjoiteta jälkikäteen uusiksi."""
    return str(kausi.get("alkupaiva") or kausi.get("alku") or "")


def _oly_kaudet(oly):
    """Suljetut kaudet aikajärjestyksessä. Kausi on suljettu silloin kun lasku
    on lähetetty: sen summat eivät enää muutu, ja tulevat maksut täsmäytetään
    sitä vastaan."""
    kaudet = [k for k in oly.get("kaudet", []) if k.get("alku") and k.get("loppu")]
    return sorted(kaudet, key=lambda k: (str(k["loppu"]), str(k["alku"])))


def oly_on_laskutettu(oly, kid):
    """Kuuluuko kirjaus suljetulle kaudelle? Laskutettua kirjausta ei muuteta
    eikä poisteta: lähetetty lasku piirretään samoista tiedoista uudelleen, ja
    ilman kirjausta se näyttäisi summia, joita kukaan ei ole laskuttanut."""
    return any(kid in {str(x) for x in (k.get("rivit") or [])}
               for k in _oly_kaudet(oly))


def oly_avoin_alku(oly):
    """Avoimen kauden alkupäivä: viimeisimmän suljetun kauden loppu, tai jos
    kausia ei ole suljettu, vanha tasauspäivä."""
    kaudet = _oly_kaudet(oly)
    if kaudet:
        return str(kaudet[-1]["loppu"])
    return siisti(str(oly.get("tasattu", "")))


def oly_avoin_loppu(oly):
    """Avoimen kauden viimeinen päivä: oletuksena eilinen.

    Kuluva päivä on kesken. Jos lasku kattaisi sen, illalla kirjautuva kulu
    jäisi pois jo lähetetystä laskusta ja tulisi myöhässä seuraavalle.
    Käyttäjän valitsema päivä on voimassa vain valintapäivän: unohtunut valinta
    jäädyttäisi muuten näkymän, eivätkä uudet kulut ilmestyisi siihen."""
    tanaan = date.today()
    valinta = oly.get("laskun_loppu") or {}
    if isinstance(valinta, dict) and valinta.get("asetettu") == tanaan.isoformat():
        try:
            return date.fromisoformat(str(valinta.get("loppu", "")))
        except ValueError:
            pass
    return tanaan - timedelta(days=1)


def _oly_vastineet(ledger, oly):
    """{rivin id: sen kauden loppu, jonka laskulla se oli vielä varauksena}.

    Pankin odottava veloitus saa kirjautuessaan uuden tunnisteen ja usein uuden
    päivän. Jos se ehti laskulle odottavana, kirjautunut rivi näyttäisi uudelta
    kululta ja laskutettaisiin toiseen kertaan. Siksi suljettu kausi muistaa
    laskuttamansa varaukset, ja kullekin etsitään samalta tililtä sama summa."""
    varatut = {str(x) for k in _oly_kaudet(oly) for x in (k.get("rivit") or [])}
    ulos = {}
    for k in _oly_kaudet(oly):
        for va in (k.get("varaukset") or []):
            try:
                d = date.fromisoformat(str(va["pvm"]))
                summa = round(float(va["summa"]), 2)
            except (KeyError, TypeError, ValueError):
                continue
            ehdokkaat = []
            for r in ledger:
                rid = str(r.get("id", ""))
                if r.get("tili") != va.get("tili") or rid in varatut or rid in ulos:
                    continue
                try:
                    ero = (date.fromisoformat(r["pvm"]) - d).days
                    sama = round(float(r["summa"]), 2) == summa
                except (KeyError, TypeError, ValueError):
                    continue
                # Kortin varaus kirjautuu enintään reilussa viikossa. Muutama
                # päivä taaksepäin: pankki voi kirjata ostopäivälle.
                if sama and -4 <= ero <= 10:
                    ehdokkaat.append((r.get("saaja") != va.get("saaja"), abs(ero), rid))
            # Varaus, joka on yhä pääkirjassa omalla tunnisteellaan, ei ole
            # vielä kirjautunut: silloin vastinetta ei ole.
            if ehdokkaat and not any(str(r.get("id")) == str(va.get("id")) for r in ledger):
                ulos[min(ehdokkaat)[2]] = str(k["loppu"])
    return ulos


def _oly_kauden_rivit(ledger, oly, kausi):
    """Suljetun kauden laskulla olleet rivit nykyisillä tunnisteillaan."""
    return ({str(x) for x in (kausi.get("rivit") or [])}
            | {rid for rid, loppu in _oly_vastineet(ledger, oly).items()
               if loppu == str(kausi.get("loppu"))})


def _oly_maksupaiva(r):
    """Päivä, jona tilisiirto tehtiin, ISO-muodossa.

    Viikonloppuna tehty siirto kirjautuu vasta seuraavana pankkipäivänä, mutta
    laskun lukijalle maksu on tehty silloin kun se lähti. OP:n arkistointiviite
    alkaa tekopäivällä. Muissa maksutavoissa (e-lasku, MAKSUPALVELU) viitteen
    päivä on laskun saapumispäivä, joten niihin tätä ei käytetä.

    Pääkirjan päivään ei kosketa: se on osa rivin tunnistetta, ja muutettuna
    seuraava haku toisi saman tapahtuman toiseen kertaan."""
    pvm = str(r.get("pvm", ""))
    selite = str(r.get("selite", "") or "")
    m = re.search(r"\bviite (20\d\d)(\d\d)(\d\d)", selite)
    try:
        if not m or "TILISIIRTO" not in selite or float(r.get("summa", "")) >= 0:
            return pvm
        tehty = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        # Pisin pankkivapaa (pääsiäinen, joulu) on neljä päivää.
        if 0 < (date.fromisoformat(pvm) - tehty).days <= 4:
            return tehty.isoformat()
    except ValueError:
        pass
    return pvm


def _oly_viimeinen_pvm(ledger):
    """Myöhäisin päivä, johon kausi voi päättyä: tänään, tai sen yli jos pankki
    on jo päivännyt tapahtuman seuraavalle pankkipäivälle."""
    return max([date.today().isoformat()]
               + [str(r.get("pvm", "")) for r in ledger
                  if str(r.get("pvm", "")) <= (date.today() + timedelta(days=7)).isoformat()])


def olympos_laskelma(ledger, oly, tanaan=None, alku_yli=None, maksut_asti=None,
                     vain_rivit=None):
    """Kotitalouden reskontra: boksi viikoittain läsnäolijoille, netti tasan,
    palautukset siirtoina jäseneltä pankkiirille, kk-hyvitykset saldosiirtoina.

    Kausi alkaa siitä, mihin edellinen lasku päättyi, ja päättyy joko tähän
    päivään tai kauden sulkemiseen. Suljetun kauden summat jäädytetään
    saataviksi, ja jäsenten myöhemmin maksamat suoritukset kuitataan niitä
    vastaan vanhimmasta alkaen — vasta yli menevä osa vaikuttaa avoimeen
    kauteen. Ilman tätä lähetetyn laskun maksu näyttäisi ennakkomaksulta
    kaudelle, jolla maksajalle ei ole vielä kertynyt kuluja.

    maksut_asti: aiempien laskujen maksut kuitataan tähän päivään asti, vaikka
    kausi päättyisi aiemmin. Tänään tullutta maksua ei saa vaatia uudelleen
    vain siksi, että lasku kattaa kulut eiliseen.

    vain_rivit: suljetun kauden rivien tunnisteet. Lähetetyllä laskulla on vain
    ne kulut, jotka siinä olivat sulkiessa: myöhemmin samoille päiville
    ilmestynyt kulu on seuraavalla laskulla eikä saa näkyä molemmissa."""
    tanaan = tanaan or date.today()
    try:
        alku = date.fromisoformat(str(alku_yli or oly_avoin_alku(oly)))
    except ValueError:
        alku = date(2000, 1, 1)
    # Vain ennen tarkastelun alkua päättyneet kaudet ovat "jo laskutettuja".
    # Jos jaksoksi valitaan suljettu kausi, se lasketaan uudelleen sellaisenaan
    # — muuten sen omat rivit suodattuisivat pois ja näkymä olisi tyhjä.
    kaudet = [k for k in _oly_kaudet(oly) if str(k["loppu"]) <= alku.isoformat()]
    # rid → sen kauden loppu, jonka laskussa rivi oli mukana
    suljetut_ridt = {str(x): str(k["loppu"]) for k in kaudet
                     for x in (k.get("rivit") or [])}
    suljetut_ridt.update({rid: loppu for rid, loppu in _oly_vastineet(ledger, oly).items()
                          if loppu <= alku.isoformat()})
    try:
        raja = date.fromisoformat(str(kaudet[0]["alku"])) if kaudet else alku
    except ValueError:
        raja = alku
    if raja > alku:
        raja = alku
    kausi_tila = []
    for k in kaudet:
        saat = {}
        for nm, v in (k.get("saatavat") or {}).items():
            try:
                saat[str(nm)] = float(v or 0)
            except (TypeError, ValueError):
                continue
        siirrot = []
        for x in (k.get("siirrot") or []):
            try:
                siirrot.append({"maksaja": str(x.get("maksaja", "")),
                                "saaja": str(x.get("saaja", "")),
                                "summa": float(x.get("summa", 0) or 0)})
            except (TypeError, ValueError, AttributeError):
                continue
        kausi_tila.append({"alku": str(k["alku"]),
                           "alkupaiva": kauden_alkupaiva(k),
                           "loppu": str(k["loppu"]),
                           "suljettu": str(k.get("suljettu", "")),
                           "yhteenveto": k.get("yhteenveto") or {},
                           "saatavat": saat,
                           "siirrot": siirrot,
                           "maksettu": {nm: 0.0 for nm in saat},
                           "maksut": []})
    jasenet = oly.get("jasenet", [])
    nimet = [j["nimi"] for j in jasenet]
    n = max(len(nimet), 1)
    pankkiiri = oly.get("pankkiiri", nimet[0] if nimet else "")
    lasna = oly.get("lasna", {})

    def vkavain(p):
        iso = p.isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"

    def lasnaolijat(vk):
        m = lasna.get(vk, {})
        ulos = [nm for nm in nimet if m.get(nm, 1)]
        return ulos or list(nimet)

    osuus = {nm: 0.0 for nm in nimet}
    boksi_osuus = {nm: 0.0 for nm in nimet}
    maksettu = {nm: 0.0 for nm in nimet}
    viikot = {}
    boksi_yht = palautus_yht = 0.0
    jaetut = {}
    oly_kat = siisti(str(oly.get("kategoria", "") or ""))
    viikkotark = {siisti(str(x)).lower() for x in oly.get("viikkojako", ["ruokaboksi"])
                  if siisti(str(x))}
    palautustark = {siisti(str(x)).lower() for x in
                    oly.get("palautustarkenteet", ["palautus", "yhteiskulupalautus"])
                    if siisti(str(x))}

    poimitut = []
    palautukset = []
    poissuljetut_rivit = []
    poisjoukko = {str(x) for x in oly.get("poissuljetut", [])}

    def _rid(r):
        return str(r.get("id") or avain(r.get("tili", ""), r.get("pvm", ""),
                                        float(r.get("summa", 0) or 0), r.get("saaja", "")))

    def viikkojako(p, m, kuvaus="", rid="", jalki="", note=""):
        # Ruokaboksi veloittaa 2-5 pv ennen maanantaitoimitusta; kulu kuuluu
        # toimitusviikolle eli maksua seuraavalle maanantaille.
        siirto = (8 - p.isoweekday()) % 7 or 7
        vk = vkavain(p + timedelta(days=siirto))
        lo = lasnaolijat(vk)
        for nm in lo:
            osuus[nm] += m / len(lo)
            boksi_osuus[nm] += m / len(lo)
        if pankkiiri in maksettu:
            maksettu[pankkiiri] += m
        viikot.setdefault(vk, {"boksi": 0.0})["boksi"] += m
        poimitut.append({"pvm": p.isoformat(), "kuvaus": kuvaus, "summa": m,
                         "tyyppi": "boksi", "vk": vk, "rid": rid, "jalki": jalki,
                         "note": note})
        return m

    def tasajako(m, tark, pvm="", kuvaus="", rid="", jalki="", note=""):
        for nm in nimet:
            osuus[nm] += m / n
        if pankkiiri in maksettu:
            maksettu[pankkiiri] += m
        jaetut[tark or "(muu)"] = jaetut.get(tark or "(muu)", 0.0) + m
        poimitut.append({"pvm": pvm, "kuvaus": kuvaus, "summa": m,
                         "tyyppi": tark or "(muu)", "rid": rid, "jalki": jalki,
                         "note": note})

    for r in ledger:
        try:
            p = date.fromisoformat(_oly_maksupaiva(r))
            s = float(r.get("summa", ""))
        except ValueError:
            continue
        kauden_jalkeen = p > tanaan
        if p > max(tanaan, maksut_asti or tanaan) or p <= raja:
            continue
        teksti = normalisoi(f"{r.get('saaja', '')} {r.get('selite', '')}")
        tark = siisti(r.get("tarkenne", "")).lower()
        omassa = bool(oly_kat) and r.get("kategoria") == oly_kat
        on_palautus = s > 0 and (tark in palautustark
                                 or (not omassa and r.get("kategoria") == "Henkil\u00f6maksut"))
        on_boksi = (not on_palautus) and ((omassa and tark in viikkotark)
                                          or "ruokaboksi" in teksti or tark == "ruokaboksi")
        on_tasan = (not on_palautus and not on_boksi) and (omassa or tark == "netti")
        if not (on_palautus or on_boksi or on_tasan):
            continue
        if kauden_jalkeen and not on_palautus:
            continue
        rid = _rid(r)
        # Jo laskutettu suljetulla kaudella. Maksu on poikkeus: siitä on voinut
        # vain osa kuulua sille kaudelle ja loppu kuitata vanhempaa laskua,
        # joka näyttäisi muuten taas maksamattomalta.
        if rid in suljetut_ridt and not on_palautus:
            continue
        if vain_rivit is not None and not on_palautus and rid not in vain_rivit:
            continue
        jalki = ""
        if p <= alku:
            # Päivämäärältään suljetulle kaudelle kuuluva rivi, joka ei ollut
            # mukana kun lasku lähetettiin — tyypillisesti pankista myöhässä
            # tullut veloitus. Taaksepäin ei enää laskuteta, joten se otetaan
            # avoimeen kauteen ja merkitään näkyviin.
            if on_palautus:
                pass  # maksut täsmäytetään erikseen
            else:
                jalki = next((k["loppu"] for k in kausi_tila
                              if k["alku"] < p.isoformat() <= k["loppu"]), alku.isoformat())
        if rid in poisjoukko:
            # Suljetulle kaudelle kuuluvaa poissuljettua riviä ei enää listata:
            # se on käsitelty kertaalleen eikä palaa mihinkään laskuun.
            if p > alku and not kauden_jalkeen:
                poissuljetut_rivit.append(
                    {"pvm": p.isoformat(), "kuvaus": r.get("saaja", ""), "summa": s,
                     "tyyppi": ("palautus" if on_palautus else
                                "boksi" if on_boksi else (tark or "(muu)")),
                     "rid": rid})
            continue
        if on_palautus:
            for j in jasenet:
                if j["nimi"] == pankkiiri:
                    continue
                if any(normalisoi(h) in teksti for h in j.get("haku", []) if h):
                    palautukset.append((p, s, j["nimi"], r.get("saaja", ""), rid))
                    break
            continue
        note = siisti(str(r.get("muistiinpano", "") or ""))
        if on_boksi:
            boksi_yht += viikkojako(p, -s, r.get("saaja", ""), rid, jalki, note)
        elif on_tasan:
            tasajako(-s, tark, p.isoformat(), r.get("saaja", ""), rid, jalki, note)
    # --- maksujen täsmäytys: ensin vanhimman lähetetyn laskun saatava ---
    for pvm_m, summa_m, jasen_m, kuvaus_m, rid_m in sorted(palautukset,
                                                           key=lambda x: x[0]):
        jaljella_m = summa_m
        for kt in kausi_tila:
            if rid_m in suljetut_ridt and kt["loppu"] >= suljetut_ridt[rid_m]:
                continue
            auki = kt["saatavat"].get(jasen_m, 0.0) - kt["maksettu"].get(jasen_m, 0.0)
            if auki <= 0.005 or jaljella_m <= 0.005:
                continue
            osa = min(auki, jaljella_m)
            kt["maksettu"][jasen_m] = kt["maksettu"].get(jasen_m, 0.0) + osa
            kt["maksut"].append({"pvm": pvm_m.isoformat(), "jasen": jasen_m,
                                 "kuvaus": kuvaus_m, "summa": osa, "rid": rid_m})
            jaljella_m -= osa
        if (jaljella_m <= 0.005 or pvm_m <= alku or pvm_m > tanaan
                or rid_m in suljetut_ridt):
            continue
        maksettu[jasen_m] = maksettu.get(jasen_m, 0.0) + jaljella_m
        if pankkiiri in maksettu:
            maksettu[pankkiiri] -= jaljella_m
        palautus_yht += jaljella_m
        poimitut.append({"pvm": pvm_m.isoformat(), "kuvaus": kuvaus_m,
                         "summa": jaljella_m, "tyyppi": "palautus",
                         "jasen": jasen_m, "rid": rid_m, "jalki": ""})

    # Positiivinen kirjaus on yhteiskulu tilien ulkopuolelta (maksaja maksoi
    # omasta pussistaan), negatiivinen yhteinen hyvitys tilien ulkopuolelta
    # (esim. käteisenä saatu palautus, joka jäi "maksajan" haltuun). Sama
    # kaava hoitaa molemmat: osuudet ja maksajan saldo liikkuvat etumerkin
    # mukaan.
    for k in oly.get("kirjaukset", []):
        try:
            p = date.fromisoformat(str(k.get("pvm", "")))
            s = float(k.get("summa", 0) or 0)
        except ValueError:
            continue
        if p > tanaan or s == 0:
            continue
        kid = _kirjaus_id(k)
        if kid in suljetut_ridt or (vain_rivit is not None and kid not in vain_rivit):
            continue
        k_jalki = ""
        if p <= alku:
            if p <= raja:
                continue
            k_jalki = next((x["loppu"] for x in kausi_tila
                            if x["alku"] < p.isoformat() <= x["loppu"]), alku.isoformat())
        osallistujat = [x for x in (k.get("osallistujat") or []) if x in nimet]
        if osallistujat:
            lo = osallistujat
        elif k.get("jako") == "lasna":
            lo = lasnaolijat(vkavain(p))
        else:
            lo = list(nimet)
        for nm in lo:
            osuus[nm] += s / max(len(lo), 1)
        poimitut.append({"pvm": str(k.get("pvm", "")), "kuvaus": k.get("kuvaus", ""),
                         "summa": s, "tyyppi": "kirjaus", "jalki": k_jalki, "kid": kid,
                         "jasen": k.get("maksaja", ""), "jakajat": list(lo)})
        mk = k.get("maksaja", "")
        if mk in maksettu:
            maksettu[mk] += s
    velka = {nm: osuus[nm] - maksettu[nm] for nm in nimet}
    # Kk-vakioiden kuukausimäärä: laskuri karttuu kuun vaihtuessa, ei siitä
    # kun kauden alusta on kulunut kuukausi (21.7. alkaneella kaudella se ei
    # siis naksahda 21.8. vaan 1.8.). Tietoinen valinta eikä laskuvirhe — kaudet ovat
    # suunnilleen kuukauden mittaisia, ja kuun vaihtuminen on sääntö jonka
    # kaikki osapuolet ymmärtävät ilman selitystä. Sivuvaikutus: kuun 1. päivänä
    # suljettu lyhyt kausi veloittaa täyden kuukauden ja kuun viimeisenä
    # päivänä suljettu ei veloita mitään.
    kk_lkm = max(0, (tanaan.year - alku.year) * 12 + tanaan.month - alku.month)
    for h in oly.get("hyvitykset", []):
        kk_h = kk_lkm
        try:
            mx = int(h.get("kk_max") or 0)
        except (TypeError, ValueError):
            mx = 0
        if mx > 0:
            kk_h = min(kk_lkm, mx)
        s = float(h.get("summa_kk", 0) or 0) * kk_h
        ja = h.get("jasenelta", "")
        if not s or ja not in velka or n < 2:
            continue
        velka[ja] += s
        for nm in nimet:
            if nm != ja:
                velka[nm] -= s / (n - 1)
    # Ruudukkoon otetaan ne viikot, joilla läsnäolo voi vaikuttaa johonkin:
    # kaudella olevat viikot ja viikot joiden boksi on maksettu kaudella
    # (maksu voi osua kauden loppuun ja toimitus sen jälkeiselle viikolle).
    # Tulevia tyhjiä viikkoja ei listata — niistä ei ole mitään jaettavaa,
    # ja jokainen ylimääräinen rivi on ruksi jota joku luulee tarvittavan.
    vk_lista = set(viikot)
    p = alku + timedelta(days=1)
    p = p - timedelta(days=p.isocalendar()[2] - 1)
    while p <= tanaan:
        vk_lista.add(vkavain(p))
        p += timedelta(days=7)
    for kt in kausi_tila:
        kt["jaljella"] = {nm: kt["saatavat"][nm] - kt["maksettu"].get(nm, 0.0)
                          for nm in kt["saatavat"]}
        kt["auki"] = sum(v for v in kt["jaljella"].values() if v > 0.005)
    return {"alku": alku.isoformat(), "loppu": tanaan.isoformat(), "kk": kk_lkm,
            "kaudet": kausi_tila,
            "nimet": nimet, "pankkiiri": pankkiiri,
            "osuus": osuus, "maksettu": maksettu, "velka": velka,
            "viikot": viikot, "vk_lista": sorted(vk_lista),
            "boksi_yht": boksi_yht, "boksi_osuus": boksi_osuus,
            "jaetut": jaetut, "tasan_yht": sum(jaetut.values()),
            "palautus_yht": palautus_yht, "kategoria": oly_kat,
            "viikkojako": sorted(viikkotark), "palautustarkenteet": sorted(palautustark),
            "poimitut": sorted(poimitut, key=lambda x: x.get("pvm", "")),
            "poissuljetut_rivit": sorted(poissuljetut_rivit, key=lambda x: x.get("pvm", ""))}


def oly_sulje_kausi(ledger, oly, loppu, alku=None, laskuta=True):
    """Sulkee kauden: laskee sen summat kertaalleen ja jäädyttää tuloksen.

    Lasku on lähtenyt, joten kauden luvut eivät saa enää elää sen mukaan mitä
    pääkirjaan myöhemmin ilmestyy. Siksi tallennetaan sekä saatavat että ne
    rivit, jotka olivat mukana: myöhemmin tuleva saman kauden veloitus
    tunnistetaan jälkijättöiseksi ja siirtyy seuraavalle laskulle sen sijaan
    että se katoaisi kokonaan.

    Saatavaksi jää vain se, mikä laskun siirroista tulee pankkiirille.
    Jäsenten keskinäiset siirrot (Viivi maksaa Sarille) tallennetaan tiedoksi,
    mutta niitä ei odoteta: pankkiirin kirjanpito ei näe niitä koskaan, ja
    odotettuna ne pitäisivät laskun avoimena vaikka kaikki olisi maksettu.

    laskuta=False sulkee kauden ilman saatavia — silloin rahat on jo siirretty
    eikä kenenkään tarvitse maksaa mitään."""
    loppu_d = date.fromisoformat(str(loppu))
    alku_s = siisti(str(alku or "")) or oly_avoin_alku(oly)
    L = olympos_laskelma(ledger, oly, tanaan=loppu_d, alku_yli=(alku_s or None))
    siirrot = tasausmaksut(L["velka"]) if laskuta else []
    saatavat = {}
    for maksaja, saaja, summa in siirrot:
        if saaja == L["pankkiiri"]:
            saatavat[maksaja] = round(saatavat.get(maksaja, 0.0) + summa, 2)
    kausi = {"alku": L["alku"], "alkupaiva": kausi_alku_nayton(L["alku"]),
             "loppu": loppu_d.isoformat(),
             "suljettu": date.today().isoformat(),
             "saatavat": saatavat,
             "siirrot": [{"maksaja": m, "saaja": sa, "summa": summa}
                         for m, sa, summa in siirrot],
             "rivit": sorted({str(x["rid"]) for x in L["poimitut"] if x.get("rid")}
                             | {str(x["kid"]) for x in L["poimitut"] if x.get("kid")}),
             "varaukset": [{"id": r["id"], "tili": r["tili"], "pvm": r["pvm"],
                            "summa": r["summa"], "saaja": r["saaja"]}
                           for r in ledger if r.get("tila") == VARAUS
                           and r["id"] in {x.get("rid") for x in L["poimitut"]}],
             "yhteenveto": {"boksi": round(L["boksi_yht"], 2),
                            "tasan": round(L["tasan_yht"], 2),
                            "palautukset": round(L["palautus_yht"], 2),
                            "osuus": {nm: round(v, 2) for nm, v in L["osuus"].items()},
                            "maksettu": {nm: round(v, 2) for nm, v in L["maksettu"].items()}}}
    oly.setdefault("kaudet", []).append(kausi)
    oly["tasattu"] = kausi["loppu"]
    oly["nayta_alku"] = oly["nayta_loppu"] = ""
    oly.pop("laskun_loppu", None)
    return kausi


def oly_avaa_kausi(oly):
    """Peruu viimeisimmän sulkemisen. Nappia painetaan väärään päivään
    useammin kuin kukaan myöntää, eikä siitä saa seurata umpikujaa."""
    kaudet = oly.get("kaudet") or []
    if not kaudet:
        return None
    viim = max(kaudet, key=lambda k: (str(k.get("loppu", "")), str(k.get("alku", ""))))
    kaudet.remove(viim)
    # Avoin kausi palaa alkamaan sieltä mistä avattu kausi alkoi — ei siitä
    # mihin se päättyi, muuten kauden rivit jäisivät kahden kauden väliin.
    jaljella = _oly_kaudet(oly)
    oly["tasattu"] = (str(jaljella[-1]["loppu"]) if jaljella
                      else str(viim.get("alku", "")))
    oly["nayta_alku"] = oly["nayta_loppu"] = ""
    oly.pop("laskun_loppu", None)
    return viim


def _eur2(v):
    """Euromäärä luettavana: 1 234,50. Miinus on oikea miinusmerkki, ja
    pyöristyksestä syntyvä "-0,00" näytetään nollana."""
    v = round(float(v), 2) + 0.0
    return f"{v:,.2f}".replace(",", "\u00a0").replace(".", ",").replace("-", "\u2212")


def _fi_pvm(iso, vuosi=True):
    """2026-10-07 → 7.10.2026 (tai 7.10.). Kelvoton arvo palautuu sellaisenaan."""
    try:
        d = date.fromisoformat(str(iso))
    except ValueError:
        return str(iso)
    return f"{d.day}.{d.month}." + (str(d.year) if vuosi else "")


def _fi_vali(alku, loppu):
    """Kauden päivät: 27.10.–26.12.2026. Vuosi toistetaan vain jos se vaihtuu."""
    if str(alku) > str(loppu):
        return f"alkaa {_fi_pvm(alku)}"
    return f"{_fi_pvm(alku, str(alku)[:4] != str(loppu)[:4])}–{_fi_pvm(loppu)}"


def _fi_viikko(vk):
    """2026-W42 → 12.–18.10.2026"""
    try:
        ma = date.fromisocalendar(int(vk[:4]), int(vk[6:]), 1)
    except ValueError:
        return vk
    su = ma + timedelta(days=6)
    if ma.month == su.month:
        return f"{ma.day}.–{su.day}.{su.month}.{su.year}"
    return f"{ma.day}.{ma.month}.–{su.day}.{su.month}.{su.year}"


def _oly_otsikko(oly):
    return (siisti(str(oly.get("otsikko", "")))
            or siisti(str(oly.get("kategoria", ""))) or "Yhteistalous")


def _oly_tilit(oly):
    return {j.get("nimi", ""): siisti(str(j.get("tili", "")))
            for j in oly.get("jasenet", []) if siisti(str(j.get("tili", "")))}


def _oly_tyyppinimi(tyyppi):
    t = str(tyyppi)
    return "Muut kulut" if t == "(muu)" else t[:1].upper() + t[1:]


def _hyvitys_kk(h, kk):
    """Montako kuukautta vakiosta kertyy tälle kaudelle."""
    try:
        mx = int(h.get("kk_max") or 0)
    except (TypeError, ValueError):
        mx = 0
    return min(kk, mx) if mx > 0 else kk


def oly_koonti(L, oly):
    """Jäsenkohtainen laskelma riveinä, jotka summautuvat maksettavaan.

    Pelkkä osuus − maksanut ei täsmää saldoon, koska kk-vakiot siirtävät
    saldoa jäseneltä toisille. Lukijan on voitava laskea oma summansa
    allekkain, joten jokainen saldoon vaikuttava erä on oma rivinsä. Luvut
    ovat sentteinä ja juuri ne, jotka näytetään; jos pyöristys jättää sentin
    eron, sekin on rivinä eikä selittämättömänä heittona.

    Palauttaa (rivit, virta): rivit = [(laji, nimi, {jäsen: senttiä}, yht)],
    virta = {jäsen: senttiä}, positiivinen = maksaa, negatiivinen = saa."""
    nimet, pankkiiri = L["nimet"], L["pankkiiri"]
    n = max(len(nimet), 1)

    def snt(d):
        return {nm: int(round(d.get(nm, 0.0) * 100)) for nm in nimet}

    rivit = []
    if any(x["tyyppi"] == "boksi" for x in L["poimitut"]):
        rivit.append(("kulu", "Ruokaboksit", snt(L["boksi_osuus"]), L["boksi_yht"]))
    for tark, v in sorted(L["jaetut"].items(), key=lambda x: -abs(x[1])):
        rivit.append(("kulu", _oly_tyyppinimi(tark), snt({nm: v / n for nm in nimet}), v))
    kirj = [x for x in L["poimitut"] if x["tyyppi"] == "kirjaus"]
    if kirj:
        osuus = {nm: 0.0 for nm in nimet}
        for x in kirj:
            lo = x["jakajat"]
            for nm in lo:
                osuus[nm] += x["summa"] / max(len(lo), 1)
        rivit.append(("kulu", "Muut kirjatut kulut ja hyvitykset", snt(osuus),
                      sum(x["summa"] for x in kirj)))
    for h in oly.get("hyvitykset", []):
        s = float(h.get("summa_kk", 0) or 0) * _hyvitys_kk(h, L["kk"])
        ja = h.get("jasenelta", "")
        if not s or ja not in nimet or n < 2:
            continue
        nimi = siisti(str(h.get("kuvaus", ""))) or "kuukausikorvaus"
        rivit.append(("kulu", f"{nimi[:1].upper() + nimi[1:]} ({ja} korvaa muille)",
                      snt({nm: s if nm == ja else -s / (n - 1) for nm in nimet}), 0.0))
    rivit.append(("summa", "Osuus yhteensä",
                  {nm: sum(r[2][nm] for r in rivit) for nm in nimet},
                  sum(r[3] for r in rivit)))
    # Jäsenten kauden aikana pankkiirille maksamat erotetaan kuluista, joita
    # kukin on maksanut: muuten pankkiirin "maksanut" näyttäisi liian pieneltä.
    saadut = {nm: 0.0 for nm in nimet}
    for x in L["poimitut"]:
        if x["tyyppi"] == "palautus":
            saadut[x["jasen"]] = saadut.get(x["jasen"], 0.0) + x["summa"]
            saadut[pankkiiri] = saadut.get(pankkiiri, 0.0) - x["summa"]
    erat = [("vahennys", "Maksanut itse yhteisiä kuluja",
             snt({nm: saadut[nm] - L["maksettu"][nm] for nm in nimet}), None)]
    if any(abs(v) > 0.005 for v in saadut.values()):
        erat.append(("vahennys", f"Jo maksettu tällä kaudella (saaja {pankkiiri})",
                     snt({nm: -v for nm, v in saadut.items()}), None))
    _, vanhat = oly_netto(L)
    if vanhat:
        vanha = {nm: vanhat.get(nm, 0.0) for nm in nimet}
        if pankkiiri in vanha:
            vanha[pankkiiri] -= sum(vanhat.values())
        erat.append(("lisays", "Aiemmilta laskuilta maksamatta", snt(vanha), None))
    virta = {nm: 0 for nm in nimet}
    for maksaja, saaja, summa, _ in oly_siirrot(L):
        virta[maksaja] = virta.get(maksaja, 0) + int(round(summa * 100))
        virta[saaja] = virta.get(saaja, 0) - int(round(summa * 100))
    ero = {nm: virta[nm] - rivit[-1][2][nm] - sum(r[2][nm] for r in erat)
           for nm in nimet}
    if any(ero.values()):
        erat.append(("lisays", "Pyöristys", ero, None))
    return rivit + erat, virta


def _oly_koontitaulu(L, oly):
    """Laskelma taulukkona. Sama taulukko raportissa ja laskussa, jotta
    pankkiiri ja maksaja katsovat varmasti samoja lukuja."""
    e = html.escape
    rivit, virta = oly_koonti(L, oly)
    nimet = L["nimet"]
    o = ['<table class="koonti"><thead><tr><th></th>'
         + "".join(f'<th class="num">{e(nm)}</th>' for nm in nimet)
         + '<th class="num yht">Kaikki yhteensä</th></tr></thead><tbody>']
    for laji, nimi, arvot, yht in rivit:
        o.append(f'<tr class="{laji}"><td>{e(nimi)}</td>'
                 + "".join(f'<td class="num">{_eur2(arvot[nm] / 100) if arvot[nm] else "–"}</td>'
                           for nm in nimet)
                 + f'<td class="num yht">{_eur2(yht) if yht else ""}</td></tr>')

    def tulos(c):
        if not c:
            return "tasan"
        return f'<span class="sana">{"maksaa" if c > 0 else "saa"}</span> {_eur2(abs(c) / 100)}'

    o.append('<tr class="tulos"><td>Lopputulos, €</td>'
             + "".join(f'<td class="num">{tulos(virta[nm])}</td>' for nm in nimet)
             + '<td class="yht"></td></tr></tbody></table>')
    return "".join(o)


def _oly_maksukortit(L, oly, vali, laskulla=True):
    """Kuka maksaa, paljonko, kenelle ja millä viestillä — se, mitä maksaja
    tarvitsee pankkisovelluksessa."""
    e = html.escape
    tilit = _oly_tilit(oly)
    siirrot = oly_siirrot(L)
    if not siirrot:
        return '<p class="tasan">Kaikki on tasan. Kenenkään ei tarvitse maksaa mitään.</p>'
    o = ['<div class="maksukortit">']
    for maksaja, saaja, summa, vanha in siirrot:
        tili = tilit.get(saaja, "")
        puuttuu = ("kysy saajalta" if laskulla else
                   "puuttuu — lisää se alla kohdassa Asetukset")
        o.append(f'<div class="maksukortti"><div class="kuka">{e(maksaja)} maksaa</div>'
                 f'<div class="paljonko">{_eur2(summa)} €</div>'
                 f'<dl><dt>Saaja</dt><dd>{e(saaja)}</dd>'
                 f'<dt>Tili</dt><dd>{e(tili) or puuttuu}</dd>'
                 f'<dt>Viesti</dt><dd>{e(_oly_otsikko(oly))} {e(vali)}</dd></dl>'
                 + (f'<p class="pikku">Summassa on mukana {_eur2(vanha)} € aiemmilta '
                    f'laskuilta.</p>' if vanha > 0.005 else "")
                 + '</div>')
    o.append('</div>')
    return "".join(o)


def _note_html(x):
    """Käyttäjän oma kuvaus rivin perään erittelyssä. Ilman tätä lasku kertoo
    vain kauppiaan nimen, ja "K-rauta Lanterna 184,75" on puolen vuoden
    päästä arvoitus myös maksajalle."""
    note = siisti(str(x.get("note", "") or ""))
    osat = f' <span class="pikku">— {html.escape(note)}</span>' if note else ""
    if x.get("jalki"):
        osat += (f'<br><span class="pikku">Edelliseltä kaudelta (päättyi '
                 f'{_fi_pvm(x["jalki"])}): ei ehtinyt silloiselle laskulle.</span>')
    return osat


ERITTELY_TYYLI = """
*{box-sizing:border-box}
body{font:14px/1.5 -apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:#26241f;
max-width:52rem;margin:2rem auto;padding:0 1rem}
h1{font:bold 1.7rem/1.3 Georgia,serif;margin:0}
h2{font-size:1.15rem;margin:2rem 0 .3rem}
h3{font-size:1rem;margin:1.3rem 0 .2rem}
p{margin:.3rem 0 .6rem}
table{border-collapse:collapse;width:100%}
td,th{padding:.28rem .5rem;text-align:left;vertical-align:top;border-bottom:1px solid #eee7db}
th{font-weight:normal;color:#6b665c;font-size:.88em;border-bottom-color:#c9c3b8}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.pikku{color:#6b665c;font-size:.88em}
.alku{color:#6b665c;margin:.2rem 0 0}
.maksukortit{display:flex;flex-wrap:wrap;gap:.8rem;margin:.6rem 0}
.maksukortti{flex:1 1 17rem;border:1.5px solid #26241f;border-radius:8px;padding:.8rem 1rem}
.kuka{font-size:1.05rem}
.paljonko{font-size:1.9rem;font-weight:bold;line-height:1.25;font-variant-numeric:tabular-nums}
.maksukortti dl{display:grid;grid-template-columns:auto 1fr;gap:.1rem .7rem;margin:.4rem 0 0}
.maksukortti dt{color:#6b665c}.maksukortti dd{margin:0}
.tasan{border:1.5px solid #26241f;border-radius:8px;padding:.8rem 1rem;font-size:1.1rem}
.koonti th.num{color:#26241f;font-weight:bold;font-size:1em}
.koonti .yht{color:#6b665c;font-weight:normal!important}
.koonti tr.summa td{font-weight:bold;border-top:1px solid #26241f}
.koonti tr.tulos td{font-weight:bold;border-top:2px solid #26241f;border-bottom:2px solid #26241f;
background:#f7f3ea}
.koonti .sana{font-weight:normal}
tr.loppu td{font-weight:bold;border-top:1px solid #26241f}
.banneri{background-size:cover;background-position:center;border-radius:8px;overflow:hidden;
margin-bottom:1rem}
.bannerivarjo{background:linear-gradient(transparent,rgba(0,0,0,.6));padding:5rem 1.2rem 1rem;
color:#fff}
.banneri h1{text-shadow:0 1px 4px rgba(0,0,0,.6)}
.banneri .alku{color:#f0ece4}
@media (max-width:600px){body{margin:1rem auto;font-size:13px}td,th{padding:.25rem .3rem}
.koonti .yht{display:none}}
@media print{@page{margin:14mm}body{margin:0;max-width:none;padding:0;font-size:11.5px}
h2,h3{break-after:avoid}tr,.maksukortti{break-inside:avoid}thead{display:table-header-group}
.banneri,.tulos td{-webkit-print-color-adjust:exact;print-color-adjust:exact}
.bannerivarjo{padding-top:3rem}}
"""


def _oly_suljettu(oly, alku, loppu):
    """Suljettu kausi, jolla on täsmälleen nämä päivät, tai None."""
    return next((k for k in _oly_kaudet(oly)
                 if alku and str(k["alku"]) == str(alku)
                 and str(k["loppu"]) == str(loppu)), None)


def _oly_laskutettu_html(L, oly, alku, loppu):
    """Huomautus, jos suljetun kauden laskelma ei enää anna laskutettua summaa.

    Lasku piirretään joka ajossa uudelleen, joten sulkemisen jälkeen muutettu
    läsnäolo tai pääkirjan rivi muuttaisi vanhaa laskua kenenkään huomaamatta.
    Laskutetut summat ovat tallessa, ja ne ovat ne jotka pätevät."""
    kausi = _oly_suljettu(oly, alku, loppu)
    if not kausi or not (kausi.get("siirrot") or kausi.get("saatavat")):
        return ""
    if kausi.get("siirrot"):
        vanhat = [(x["maksaja"], x["saaja"], round(float(x["summa"]), 2))
                  for x in kausi["siirrot"]]
        nyt = tasausmaksut(L["velka"])
    else:
        # Vanhin muoto: tallessa on vain pankkiirille tuleva osa.
        vanhat = [(nm, L["pankkiiri"], round(float(v), 2))
                  for nm, v in kausi["saatavat"].items()]
        nyt = [x for x in tasausmaksut(L["velka"]) if x[1] == L["pankkiiri"]]
    if sorted(vanhat) == sorted((a, b, round(c, 2)) for a, b, c in nyt):
        return ""
    e = html.escape
    lista = ", ".join(f"{e(a)} {_eur2(c)} € (saaja {e(b)})" for a, b, c in vanhat)
    return (f'<p class="tasan"><b>Tämä lasku lähetettiin summilla: {lista}.</b> Ne ovat '
            'voimassa. Tietoja on muutettu lähettämisen jälkeen, joten alla oleva '
            'laskelma antaa eri summan.</p>')


def olympos_erittely_html(ledger, alku=None, loppu=None, alkupaiva=None):
    """Itsenäinen, tulostusystävällinen lasku (selaimesta: tulosta → PDF).

    Lukija on maksaja, joka ei tunne ohjelmaa: ensin mitä maksetaan ja minne,
    sitten miten summa syntyi, lopuksi yksittäiset kulut. Ohjelman sisäisiä
    sanoja (pankkiiri, tarkenne, saatava) ei käytetä.

    Ilman rajausta erittely näyttää avoimen kauden. Suljetulle kaudelle
    annetaan sen omat päivät, jolloin syntyy juuri se lasku joka lähetettiin
    — kausi lasketaan silloin uudelleen sellaisenaan. alkupaiva on kauteen
    merkitty alkupäivä; se annetaan erikseen, jotta jo lähetetyn laskun
    otsikko pysyy sellaisena kuin se lähti."""
    oly = lue_olympos()
    try:
        loppu_d = date.fromisoformat(str(loppu)) if loppu else None
    except ValueError:
        loppu_d = None
    suljettu = _oly_suljettu(oly, alku, loppu) or {}
    L = olympos_laskelma(ledger, oly, tanaan=loppu_d or oly_avoin_loppu(oly),
                         alku_yli=(alku or None),
                         vain_rivit=(_oly_kauden_rivit(ledger, oly, suljettu)
                                     if suljettu.get("rivit") else None),
                         maksut_asti=None if loppu_d else date.today())
    alkuteksti = str(alkupaiva or kausi_alku_nayton(L["alku"]))
    vali = _fi_vali(alkuteksti, L["loppu"])
    e = html.escape
    nimet, pankkiiri = L["nimet"], L["pankkiiri"]
    n = max(len(nimet), 1)
    otsikko = _oly_otsikko(oly)
    # Valinnainen paikallinen taustakuva: raportit/tausta.(jpg|jpeg|png|webp)
    tausta = next((t for t in ("tausta.jpg", "tausta.jpeg", "tausta.png", "tausta.webp")
                   if (RAPORTIT / t).exists()), "")
    ylos = f'<h1>{e(otsikko)}: yhteiset kulut</h1><p class="alku">{e(vali)}</p>'
    if tausta:
        ylos = (f'<div class="banneri" style="background-image:url(\'{e(tausta)}\')">'
                f'<div class="bannerivarjo">{ylos}</div></div>')
    o = ['<!DOCTYPE html><html lang="fi"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width,initial-scale=1">',
         f'<title>{e(otsikko)}-erittely {e(alkuteksti)} – {e(L["loppu"])}</title>',
         f'<style>{ERITTELY_TYYLI}</style></head><body>', ylos,
         '<h2>Maksettavaa</h2>', _oly_laskutettu_html(L, oly, alku, loppu),
         _oly_maksukortit(L, oly, vali)]

    o.append('<h2>Mistä summa muodostuu</h2>'
             '<p class="pikku">Lue oma sarakkeesi ylhäältä alas: osuutesi kuluista, '
             'siitä pois se, minkä olet jo maksanut. Miinus pienentää maksettavaa. '
             'Kaikki luvut ovat euroja.</p>' + _oly_koontitaulu(L, oly))

    o.append('<h2>Kulut yksitellen</h2>')
    if not L["poimitut"]:
        o.append('<p>Kaudella ei ole kuluja.</p>')
    lasna = oly.get("lasna", {})
    boksit = [x for x in L["poimitut"] if x["tyyppi"] == "boksi"]
    if boksit:
        o.append('<h3>Ruokaboksit</h3><p class="pikku">Jaetaan niiden kesken, jotka olivat '
                 'paikalla toimitusviikolla. Boksi veloitetaan toimitusta edeltävällä '
                 'viikolla.</p><table><thead><tr><th>Toimitusviikko</th><th>Veloitettu</th>'
                 '<th>Jaetaan</th><th class="num">Hinta</th>'
                 '<th class="num">Kukin maksaa</th></tr></thead><tbody>')
        for x in boksit:
            lo = [nm for nm in nimet if lasna.get(x["vk"], {}).get(nm, 1)] or nimet
            jako = "kaikki" if len(lo) == len(nimet) else ", ".join(lo)
            o.append(f'<tr><td>{e(_fi_viikko(x["vk"]))}{_note_html(x)}</td>'
                     f'<td>{_fi_pvm(x["pvm"], False)}</td><td>{e(jako)}</td>'
                     f'<td class="num">{_eur2(x["summa"])}</td>'
                     f'<td class="num">{_eur2(x["summa"] / len(lo))}</td></tr>')
        o.append(f'<tr class="loppu"><td colspan="3">Yhteensä</td>'
                 f'<td class="num">{_eur2(L["boksi_yht"])}</td><td></td></tr></tbody></table>')
    tasan = [x for x in L["poimitut"] if x["tyyppi"] not in ("boksi", "palautus", "kirjaus")]
    if tasan:
        o.append('<h3>Tasan jaettavat kulut</h3><table><thead><tr><th>Kulu</th>'
                 '<th>Veloitettu</th><th>Laskuttaja</th><th class="num">Hinta</th>'
                 '<th class="num">Kukin maksaa</th></tr></thead><tbody>')
        for x in sorted(tasan, key=lambda x: (str(x["tyyppi"]), x["pvm"])):
            o.append(f'<tr><td>{e(_oly_tyyppinimi(x["tyyppi"]))}</td>'
                     f'<td>{_fi_pvm(x["pvm"], False)}</td>'
                     f'<td>{e(str(x["kuvaus"]))}{_note_html(x)}</td>'
                     f'<td class="num">{_eur2(x["summa"])}</td>'
                     f'<td class="num">{_eur2(x["summa"] / n)}</td></tr>')
        o.append(f'<tr class="loppu"><td colspan="3">Yhteensä</td>'
                 f'<td class="num">{_eur2(L["tasan_yht"])}</td>'
                 f'<td class="num">{_eur2(L["tasan_yht"] / n)}</td></tr></tbody></table>')
    kirj = [x for x in L["poimitut"] if x["tyyppi"] == "kirjaus"]
    if kirj:
        o.append('<h3>Muut kulut ja hyvitykset</h3><table><thead><tr><th>Mitä</th>'
                 '<th>Päivä</th><th>Kuka maksoi</th><th>Jaetaan</th>'
                 '<th class="num">Summa</th><th class="num">Kukin</th></tr></thead><tbody>')
        for x in kirj:
            lo = x["jakajat"]
            jako = "kaikki" if len(lo) == len(nimet) else ", ".join(lo)
            kuka = (f'{e(str(x.get("jasen", "")))} maksoi' if x["summa"] > 0
                    else f'hyvitys, jonka {e(str(x.get("jasen", "")))} sai')
            o.append(f'<tr><td>{e(str(x["kuvaus"]))}{_note_html(x)}</td>'
                     f'<td>{_fi_pvm(x["pvm"], False)}</td><td>{kuka}</td><td>{e(jako)}</td>'
                     f'<td class="num">{_eur2(x["summa"])}</td>'
                     f'<td class="num">{_eur2(x["summa"] / max(len(lo), 1))}</td></tr>')
        o.append('</tbody></table>')
    vakiot = [(h, _hyvitys_kk(h, L["kk"])) for h in oly.get("hyvitykset", [])]
    vakiot = [(h, kk) for h, kk in vakiot
              if kk and float(h.get("summa_kk", 0) or 0) and h.get("jasenelta") in nimet]
    if vakiot and n > 1:
        o.append('<h3>Kuukausikorvaukset</h3><ul>')
        for h, kk in vakiot:
            s_kk = float(h.get("summa_kk", 0) or 0)
            o.append(f'<li>{e(str(h.get("kuvaus", "")))}: {e(str(h["jasenelta"]))} korvaa '
                     f'muille {_eur2(s_kk)} €/kk × {kk} kk = {_eur2(s_kk * kk)} €, eli '
                     f'{_eur2(s_kk * kk / (n - 1))} € kullekin muulle.</li>')
        o.append('</ul>')
    pal = [x for x in L["poimitut"] if x["tyyppi"] == "palautus"]
    if pal:
        o.append('<h3>Tällä kaudella jo maksettu</h3><ul>')
        o += [f'<li>{e(str(x.get("jasen", "")))} maksoi {_fi_pvm(x["pvm"])} '
              f'{_eur2(x["summa"])} € (saaja {e(pankkiiri)}).</li>' for x in pal]
        o.append('</ul>')

    # Maksaja näkee tästä, että hänen edellinen maksunsa on tullut perille
    # eikä ole mukana uudessa summassa.
    if L["kaudet"] and L["kaudet"][-1]["saatavat"]:
        kt = L["kaudet"][-1]
        o.append(f'<h2>Edellinen lasku ({e(_fi_vali(kt["alkupaiva"], kt["loppu"]))})</h2><ul>')
        for nm, summa in sorted(kt["saatavat"].items()):
            auki = kt["jaljella"].get(nm, 0.0)
            pvmt = ", ".join(_fi_pvm(m["pvm"]) for m in kt["maksut"] if m["jasen"] == nm)
            if auki <= 0.005:
                tila = f'maksettu {pvmt} ✓'
            else:
                tila = (f'maksamatta {_eur2(auki)} €, mukana tämän laskun summassa'
                        + (f' (osa maksettu {pvmt})' if pvmt else ""))
            o.append(f'<li>{e(nm)} {_eur2(summa)} €: {tila}</li>')
        o.append('</ul>')
    o.append(f'<p class="pikku" style="margin-top:2rem">Laskettu {_fi_pvm(date.today().isoformat())}. '
             f'Osuudet on pyöristetty sentteihin.</p></body></html>')
    return "".join(o)


def _oly_epailyt(ledger, oly, L):
    """Rivikohtaiset varoitukset: {rid: teksti}.

    Kaksi virhettä, jotka vääristävät laskun hiljaa: jäsenen maksu, jolta
    puuttuu tarkenne (se jaettaisiin hyvityksenä kaikille ja vanha lasku jäisi
    auki), ja jo laskutettu veloitus, joka on tullut pankista toiseen kertaan."""
    suljetut = {str(x) for k in _oly_kaudet(oly) for x in (k.get("rivit") or [])}
    laskutetut = {(r["pvm"], round(-float(r["summa"]), 2)) for r in ledger
                  if r.get("id") in suljetut}
    rivi = {r["id"]: r for r in ledger}
    ulos = {}
    for x in L["poimitut"]:
        rid = x.get("rid")
        if not rid or x["tyyppi"] == "palautus":
            continue
        if x.get("jalki") and (x["pvm"], round(x["summa"], 2)) in laskutetut:
            ulos[rid] = ("Saman päivän sama summa on jo edellisellä laskulla. "
                         "Jos tämä on sama veloitus, sulje rivi pois.")
        elif x["summa"] < 0:
            r = rivi.get(rid, {})
            teksti = normalisoi(f"{r.get('saaja', '')} {r.get('selite', '')}")
            nm = next((j["nimi"] for j in oly.get("jasenet", [])
                       if any(h and normalisoi(h) in teksti for h in j.get("haku", []))), "")
            if nm and L["palautustarkenteet"]:
                ulos[rid] = (f"Näyttää jäsenen maksulta ({nm}), mutta jaetaan nyt "
                             f"hyvityksenä kaikille. Anna riville pääkirjassa tarkenne "
                             f"”{L['palautustarkenteet'][-1]}”.")
    return ulos


def _oly_jalkeen_html(ledger, oly, L):
    """Huomautus kuluista, jotka on jo kirjattu kauden viimeisen päivän
    jälkeen. Ne eivät katoa vaan tulevat seuraavalle laskulle, mutta käyttäjän
    on nähtävä ne ennen kuin lasku lähtee."""
    viimeinen = _oly_viimeinen_pvm(ledger)
    if L["loppu"] >= viimeinen:
        return ""
    M = olympos_laskelma(ledger, oly, tanaan=date.fromisoformat(viimeinen))
    uudet = [x for x in M["poimitut"] if str(x["pvm"]) > L["loppu"]]
    if not uudet:
        return ""
    e = html.escape
    lista = "".join(
        f'<li>{_fi_pvm(x["pvm"])} {e(str(x["kuvaus"]))} {_eur2(abs(x["summa"]))} €'
        + (" (jäsenen maksu)" if x["tyyppi"] == "palautus" else
           " (hyvitys)" if x["summa"] < 0 else "") + '</li>' for x in uudet)
    return (f'<div class="huomio">Kausi päättyy {_fi_pvm(L["loppu"])}, mutta sen jälkeen '
            f'on jo kirjattu:<ul>{lista}</ul>Nämä tulevat seuraavalle laskulle. '
            f'<button id="ol-tanaan" data-pvm="{max(max(str(x["pvm"]) for x in uudet), date.today().isoformat())}">Ota mukaan tälle '
            f'laskulle</button></div>')


def olympos_osio(ledger, cfg=None):
    """Yhteistalouden työnäkymä siinä järjestyksessä kuin sitä käytetään:
    tilanne, puuttuvien kulujen lisäys, tarkistus, laskutus, asetukset."""
    oly = lue_olympos()
    n_alku = siisti(str(oly.get("nayta_alku", "")))
    n_loppu = siisti(str(oly.get("nayta_loppu", "")))
    try:
        tan = date.fromisoformat(n_loppu) if n_loppu else oly_avoin_loppu(oly)
    except ValueError:
        tan = oly_avoin_loppu(oly)
    rajaus = bool(n_alku or n_loppu)
    L = olympos_laskelma(ledger, oly, tanaan=tan, alku_yli=(n_alku or None),
                         maksut_asti=None if rajaus else date.today())
    e = html.escape
    eur2 = _eur2
    nimet, lasna = L["nimet"], oly.get("lasna", {})
    alku_n = kausi_alku_nayton(L["alku"])
    vali = _fi_vali(alku_n, L["loppu"])
    otsikko = _oly_otsikko(oly)
    maksaja_optiot = "".join(f"<option>{e(nm)}</option>" for nm in nimet)

    # --- pääkirjasta poimitut rivit
    epailyt = _oly_epailyt(ledger, oly, L)
    rt = ['<table><tr><th>Päivä</th><th>Mitä</th><th>Laji</th><th class="num">€</th>'
          '<th></th></tr>']
    for x in L["poimitut"]:
        if x["tyyppi"] == "palautus" or not x.get("rid"):
            continue
        rid = e(str(x["rid"]))
        merkki = (f'<br><span class="pikkuteksti">Edelliseltä kaudelta (päättyi '
                  f'{_fi_pvm(x["jalki"])}), tulee tälle laskulle</span>'
                  if x.get("jalki") else "")
        if x["rid"] in epailyt:
            merkki += f'<br><span class="ol-varoitus">⚠ {e(epailyt[x["rid"]])}</span>'
        note = siisti(str(x.get("note", "") or ""))
        kuvaus = e(str(x["kuvaus"]))
        # Kuvausta tarjotaan vain nimettömille riveille: ruokaboksi, sähkö ja
        # netti kertovat jo nimessään mitä ovat, eikä joka riville tarvita
        # tyhjää kehotusta. Jo kirjoitettu kuvaus näkyy silti aina.
        if note or str(x["tyyppi"]) == "(muu)":
            note_html = (f'<span class="olnote">{e(note)}</span>' if note else
                         '<span class="olnote tyhja">lisää kuvaus</span>')
            kuvaus += (f'<br><a href="#" class="olnotemuokkaa" data-rid="{rid}" '
                       f'data-note="{e(note)}" title="näkyy myös laskulla">'
                       f'{note_html}</a>')
        laji = "Ruokaboksi" if x["tyyppi"] == "boksi" else _oly_tyyppinimi(x["tyyppi"])
        rt.append(f'<tr><td>{_fi_pvm(x["pvm"])}</td><td>{kuvaus}{merkki}</td>'
                  f'<td>{e(laji)}</td><td class="num">{eur2(x["summa"])}</td>'
                  f'<td><a href="#" class="olpoissulje" data-rid="{rid}">sulje pois</a></td></tr>')
    for x in L.get("poissuljetut_rivit", []):
        rt.append(f'<tr class="ol-pois"><td>{_fi_pvm(x["pvm"])}</td>'
                  f'<td><s>{e(str(x["kuvaus"]))}</s> ei mukana</td><td></td>'
                  f'<td class="num">{eur2(abs(x["summa"]))}</td>'
                  f'<td><a href="#" class="olotamukaan" data-rid="{e(str(x["rid"]))}">'
                  f'ota mukaan</a></td></tr>')
    if len(rt) == 1:
        rt.append('<tr><td colspan="5" class="pikkuteksti">Ei kuluja tällä kaudella. '
                  'Tarkista poimintakategoria kohdasta Asetukset.</td></tr>')
    rt.append("</table>")

    # --- käsin lisätyt kulut ja hyvitykset
    mukana = {x["kid"] for x in L["poimitut"] if x.get("kid")}
    KT_OTSIKKO = ('<table><tr><th>Päivä</th><th>Mitä</th><th>Kuka maksoi</th>'
                  '<th>Jaetaan</th><th class="num">€</th><th class="num">Kukin €</th>'
                  '<th></th></tr>')
    kt, aiemmat = [KT_OTSIKKO], [KT_OTSIKKO]
    for k in oly.get("kirjaukset", []):
        kid = _kirjaus_id(k)
        # Vanhalle päivälle lisätty kirjaus tulee avoimelle laskulle, joten
        # pelkkä päivämäärä ei kerro kuuluuko se jo laskutettuihin.
        ennen = kid not in mukana and str(k.get("pvm", "")) <= L["alku"]
        k_summa = float(k.get("summa", 0) or 0)
        lo = [x for x in (k.get("osallistujat") or []) if x in nimet]
        if not lo and k.get("jako") == "lasna":
            try:
                iso = date.fromisoformat(str(k.get("pvm", ""))).isocalendar()
                raw = lasna.get(f"{iso[0]}-W{iso[1]:02d}", {})
                lo = [nm for nm in nimet if raw.get(nm, 1)]
            except ValueError:
                pass
        lo = lo or list(nimet)
        kuka = e(str(k.get("maksaja", ""))) + (" (sai hyvityksen)" if k_summa < 0 else "")
        muokkaa = ("" if ennen else
                   f'<a href="#" class="olkmuokkaa" data-kid="{e(kid)}" '
                   f'data-k="{e(json.dumps({"pvm": k.get("pvm", ""), "kuvaus": k.get("kuvaus", ""), "maksaja": k.get("maksaja", ""), "summa": k_summa, "osallistujat": lo}, ensure_ascii=False))}">'
                   f'muokkaa</a> · ')
        poista = ('<span class="pikkuteksti">laskutettu</span>'
                  if oly_on_laskutettu(oly, kid) else
                  f'<a href="#" class="olpoisto" data-kid="{e(kid)}">poista</a>')
        tuleva = (' <span class="pikkuteksti">(kauden jälkeen, ei mukana tällä laskulla)</span>'
                  if str(k.get("pvm", "")) > L["loppu"] else "")
        (aiemmat if ennen else kt).append(
            f'<tr><td>{_fi_pvm(k.get("pvm", ""))}</td>'
            f'<td>{e(str(k.get("kuvaus", "")))}{tuleva}</td><td>{kuka}</td>'
            f'<td>{"kaikki" if len(lo) == len(nimet) else e(", ".join(lo))}</td>'
            f'<td class="num">{eur2(k_summa)}</td>'
            f'<td class="num">{eur2(k_summa / max(len(lo), 1))}</td>'
            f'<td class="ol-toiminnot">{muokkaa}{poista}</td></tr>')
    kirjaukset = ("".join(kt) + "</table>" if len(kt) > 1 else
                  '<p class="pikkuteksti">Tällä kaudella ei ole vielä käsin lisättyjä kuluja.</p>')
    # Aiempien kausien kirjaukset eivät kuulu tämän kauden laskelmaan eivätkä
    # sen näkymään, mutta laskut piirretään niistä, joten ne ovat luettavissa
    # taitoksen takana.
    if len(aiemmat) > 1:
        kirjaukset += (f'<details class="ol-aiemmat"><summary>Aiempien kausien '
                       f'kirjaukset ({len(aiemmat) - 1})</summary>'
                       + "".join(aiemmat) + "</table></details>")
    osallistujaruudut = "".join(
        f'<label><input type="checkbox" class="ol-osall" value="{e(nm)}" checked> '
        f'{e(nm)}</label>' for nm in nimet)
    lomake = (
        f'<div class="ol-lomake" id="ol-lomake" data-alku="{e(alku_n)}" data-loppu="{e(L["loppu"])}">'
        '<div class="ol-laji"><label><input type="radio" name="ol-laji" value="kulu" checked> '
        'Joku maksoi yhteisen kulun</label>'
        '<label><input type="radio" name="ol-laji" value="hyvitys"> '
        'Joku sai yhteistä rahaa (palautus, hyvitys)</label></div>'
        '<div class="ol-kentat">'
        '<label class="lev">Mitä?<input id="ol-kuvaus" placeholder="esim. puutarhuri"></label>'
        '<label>Summa €<input id="ol-summa" inputmode="decimal" placeholder="0,00"></label>'
        f'<label>Päivä<input type="date" id="ol-pvm" value="{e(max(L["loppu"], alku_n))}"></label>'
        f'<label><span id="ol-maksajaotsikko">Kuka maksoi?</span>'
        f'<select id="ol-maksaja">{maksaja_optiot}</select></label></div>'
        f'<div class="ol-jako"><span>Jaetaan näiden kesken:</span>{osallistujaruudut}</div>'
        '<p class="ol-esikatselu" id="ol-esikatselu" aria-live="polite"></p>'
        '<button id="ol-lisaa" class="ol-paa">Lisää</button> '
        '<button id="ol-peru" class="kevyt" hidden>peru muokkaus</button></div>')

    # --- läsnäolo
    lt = ['<table><tr><th>Viikko</th>'] + [f'<th class="kesk">{e(nm)}</th>' for nm in nimet]
    lt.append('<th class="num">Boksi €</th><th class="num">Kukin €</th></tr>')
    for vk in L["vk_lista"]:
        raw = lasna.get(vk, {})
        lo = [nm for nm in nimet if raw.get(nm, 1)] or nimet
        solut = ""
        for nm in nimet:
            a = 1 if raw.get(nm, 1) else 0
            merkki = "✓" if a else "–"
            solut += (f'<td class="olpres" data-vk="{e(vk)}" data-nimi="{e(nm)}" '
                      f'data-arvo="{a}" title="klikkaa: läsnä / poissa">'
                      f'<span class="olmerkki">{merkki}</span></td>')
        b = L["viikot"].get(vk, {}).get("boksi", 0.0)
        lt.append(f'<tr><td>{e(_fi_viikko(vk))}</td>{solut}'
                  f'<td class="num olluku">{eur2(b) if b else ""}</td>'
                  f'<td class="num olluku">{eur2(b / len(lo)) if b else ""}</td></tr>')
    if L["boksi_yht"]:
        summat = "".join(f'<td class="num olluku"><b>{eur2(L["boksi_osuus"][nm])}</b></td>'
                         for nm in nimet)
        lt.append(f'<tr><td><b>Osuus yhteensä €</b></td>{summat}'
                  f'<td class="num olluku"><b>{eur2(L["boksi_yht"])}</b></td><td></td></tr>')
    lt.append("</table>")
    vihje = "" if L["boksi_yht"] else ('<p class="pikkuteksti">⚠ Kaudelta ei löytynyt '
                                      'ruokaboksin veloituksia pääkirjasta.</p>')

    # --- kk-vakiot
    n_j = max(len(nimet), 1)
    vt = ['<table><tr><th>Mitä</th><th>Kuka korvaa</th><th class="num">€/kk</th>'
          '<th class="num">Kuukausia</th><th class="num">Yhteensä €</th>'
          '<th class="num">Muut saavat, kukin €</th><th></th></tr>']
    for i, h in enumerate(oly.get("hyvitykset", [])):
        s_kk = float(h.get("summa_kk", 0) or 0)
        kk_h = _hyvitys_kk(h, L["kk"])
        katto = f' (enintään {h["kk_max"]})' if h.get("kk_max") else ""
        vt.append(f'<tr><td>{e(str(h.get("kuvaus", "")))}</td>'
                  f'<td>{e(str(h.get("jasenelta", "")))}</td>'
                  f'<td class="num">{eur2(s_kk)}</td><td class="num">{kk_h}{e(katto)}</td>'
                  f'<td class="num">{eur2(s_kk * kk_h)}</td>'
                  f'<td class="num">{eur2(s_kk * kk_h / (n_j - 1)) if n_j > 1 else "–"}</td>'
                  f'<td><a href="#" class="olvakiopoisto" data-i="{i}">poista</a></td></tr>')
    vakiot = "".join(vt) + "</table>" if len(vt) > 1 else ""

    # --- asetukset
    nykyinen = L["kategoria"]
    puuttuu = ""
    if cfg:
        optiot = [f'<option value=""{"" if nykyinen else " selected"}>— ei käytössä —</option>']
        loytyi = False
        for k in sorted(cfg.get("kategoriat", {}), key=str.lower):
            sel = " selected" if k == nykyinen else ""
            loytyi = loytyi or bool(sel)
            optiot.append(f"<option{sel}>{e(k)}</option>")
        if nykyinen and not loytyi:
            optiot.append(f"<option selected>{e(nykyinen)}</option>")
            puuttuu = (' <span class="pikkuteksti">⚠ kategoriaa ei vielä ole pääkirjassa — '
                       "rivit poimitaan toistaiseksi vain vanhoilla tunnisteilla</span>")
        optiot.append('<option value="__uusi__">+ uusi kategoria…</option>')
        katvalinta = f'<select id="ol-kat">{"".join(optiot)}</select>'
    else:
        katvalinta = f'"{e(nykyinen)}"'
    tilit = _oly_tilit(oly)
    tilikentat = "".join(
        f'<tr><td>{e(nm)}</td><td><input class="ol-tili" data-nimi="{e(nm)}" size="34" '
        f'value="{e(tilit.get(nm, ""))}" placeholder="FI…"></td></tr>' for nm in nimet)
    asetukset = (
        '<details class="ol-taitos" id="ol-asetukset"><summary>Asetukset</summary>'
        '<h4>Laskulla näkyvät tiedot</h4><table class="ol-asetustaulu">'
        f'<tr><td>Otsikko</td><td><input id="ol-otsikko" size="20" value="{e(otsikko)}"></td></tr>'
        f'<tr><td colspan="2" class="pikkuteksti">Tilinumerot, joille maksetaan:</td></tr>'
        f'{tilikentat}</table>'
        '<p class="pikkuteksti">Taustakuva: tallenna kuva nimellä raportit/tausta.jpg.</p>'
        '<h4>Mitkä pääkirjan rivit ovat yhteisiä kuluja</h4>'
        f'<p>Kategorian {katvalinta} rivit.{puuttuu} Tarkenne ratkaisee jaon:</p>'
        '<table class="ol-asetustaulu">'
        f'<tr><td>Läsnäolon mukaan</td><td><input id="ol-viikkotark" size="28" '
        f'value="{e(", ".join(L["viikkojako"]))}" title="pilkuin eroteltuna"></td></tr>'
        f'<tr><td>Jäsenen maksu {e(L["pankkiiri"])}lle</td><td><input id="ol-palautustark" size="28" '
        f'value="{e(", ".join(L["palautustarkenteet"]))}" title="pilkuin eroteltuna"></td></tr>'
        '<tr><td>Kaikki muut</td><td>jaetaan tasan</td></tr></table>'
        '<p class="pikkuteksti">Ruokaboksi tunnistetaan lisäksi nimestä.</p>'
        '<h4>Katso muuta jaksoa</h4>'
        f'<p><input type="date" id="ol-nayta-alku" value="{e(alku_n)}"> – '
        f'<input type="date" id="ol-nayta-loppu" value="{e(L["loppu"])}"> '
        '<button id="ol-nayta">näytä</button></p>'
        '<p class="pikkuteksti">Vaikuttaa vain tähän näkymään, ei laskuun. '
        'Molemmat päivät ovat mukana.</p></details>')
    jalkeen = "" if rajaus else _oly_jalkeen_html(ledger, oly, L)
    rajattu = ("" if not rajaus else
               f'<p class="huomio">Katsot rajattua jaksoa {e(vali)}, et koko avointa kautta. '
               f'<button id="ol-nayta-kaikki">Palaa avoimeen kauteen</button></p>')
    n_epaily = (f'<p class="huomio">⚠ {len(epailyt)} poimittua kulua kannattaa tarkistaa '
                f'ennen laskun lähettämistä — ks. <a href="#ol-poimitut">Pääkirjasta '
                f'poimitut kulut</a>.</p>' if epailyt else "")
    avaa_nappi = ('' if not L["kaudet"] else
                  '<p><button id="ol-avaa" class="kevyt" title="peruu viimeisimmän '
                  'sulkemisen ja palauttaa kauden avoimeksi">Peru viimeisin sulkeminen'
                  '</button></p>')
    return (
        f'<details id="yhteistalous"><summary><h2 style="display:inline">{e(otsikko)}: '
        f'yhteiset kulut {e(vali)}</h2></summary><div class="pkortti">'
        f'{rajattu}{jalkeen}{n_epaily}'
        f'<h3>Tilanne nyt</h3>{_oly_maksukortit(L, oly, vali, laskulla=False)}'
        f'<details class="ol-taitos" open><summary>Mistä summat muodostuvat</summary>'
        f'{_oly_koontitaulu(L, oly)}</details>'
        f'<p><a class="ol-laskulinkki" href="yhteistalous_erittely.html" target="_blank" '
        f'rel="noopener">🖨 Avaa lasku</a> <span class="pikkuteksti">Lähetettävä versio '
        f'uuteen välilehteen. Tallenna PDF:ksi selaimen tulostuksesta.</span></p>'
        f'<h3>Lisää kulu tai hyvitys</h3><p class="pikkuteksti">Kaikki, mikä ei näy '
        f'pääkirjassa: jonkun omasta pussistaan maksama kulu tai jollekin yhteisesti '
        f'palautettu raha.</p>{lomake}{kirjaukset}'
        f'<h3>Ketkä olivat paikalla</h3><p class="pikkuteksti">Viikon ruokaboksi jaetaan '
        f'paikalla olleiden kesken. Klikkaa merkkiä: ✓ paikalla, – poissa. Jos kaikki ovat '
        f'poissa, boksi jaetaan kaikille.</p>{vihje}{"".join(lt)}'
        f'<p class="pikkuteksti"><button type="button" id="ol-paivita" hidden>'
        f'päivitä eurot</button> <span id="ol-lasnatila"></span></p>'
        f'<h3 id="ol-poimitut">Pääkirjasta poimitut kulut</h3><p class="pikkuteksti">Tulevat '
        f'mukaan itsestään. Sulje pois rivi, joka ei kuulu tälle laskulle.</p>{"".join(rt)}'
        f'<h3>Kuukausikorvaukset</h3><p class="pikkuteksti">Toistuva korvaus, jonka yksi '
        f'maksaa muille, esim. sähköauton lataus. Kuukausi kertyy kuun vaihtuessa: tällä '
        f'kaudella {L["kk"]} kk.</p>{vakiot}'
        f'<details class="ol-taitos"><summary>Lisää kuukausikorvaus</summary>'
        f'<div class="ol-kentat"><label>Mitä?<input id="ol-vk-kuvaus"></label>'
        f'<label>Kuka korvaa?<select id="ol-vk-jasen">{maksaja_optiot}</select></label>'
        f'<label>€/kk<input id="ol-vk-summa" inputmode="decimal"></label>'
        f'<label>Enintään kk (tyhjä = jatkuva)<input id="ol-vk-kk" inputmode="numeric"></label>'
        f'</div><button id="ol-vk-lisaa">Lisää</button></details>'
        f'<h3>Laskutus</h3><ol class="ol-vaiheet"><li>Tarkista summat ja '
        f'<a href="yhteistalous_erittely.html" target="_blank" rel="noopener">avaa lasku</a>.</li>'
        f'<li>Lähetä se maksajille.</li>'
        f'<li>Sulje kausi: <input type="date" id="ol-kausi-alku" value="{e(alku_n)}" '
        f'title="ensimmäinen kauteen kuuluva päivä"> – '
        f'<input type="date" id="ol-kausi-loppu" value="{e(L["loppu"])}" '
        f'title="viimeinen kauteen kuuluva päivä"> '
        f'<button id="ol-sulje" class="ol-paa">Lasku lähetetty, sulje kausi</button></li></ol>'
        f'<p class="pikkuteksti">Kausi päättyy oletuksena eiliseen, koska tälle päivälle '
        f'voi vielä tulla kuluja. Kun vaihdat loppupäivän, summat ja lasku lasketaan '
        f'uudelleen.</p>'
        f'<p class="pikkuteksti">Sulkemisen jälkeen summat eivät enää muutu, uusi kausi alkaa '
        f'seuraavasta päivästä, ja {e(L["pankkiiri"])}lle tulevat maksut kuitataan laskulle '
        f'itsestään. Myöhässä tulevat kulut siirtyvät seuraavalle laskulle.</p>'
        f'<p class="pikkuteksti">Onko rahat jo siirretty? '
        f'<button id="ol-tasaa" class="kevyt">Sulje kausi ilman laskua</button></p>'
        f'{_oly_kaudet_html(L, eur2)}{avaa_nappi}{asetukset}</div></details>')


def _oly_kaudet_html(L, eur2):
    """Lähetetyt laskut ja niiden maksutilanne, uusin ensin."""
    e = html.escape
    if not L["kaudet"]:
        return ""
    osat = ['<h3>Lähetetyt laskut</h3><table><tr><th>Kausi</th><th>Maksaja</th>'
            '<th class="num">Lasku €</th><th class="num">Maksettu €</th>'
            '<th class="num">Avoinna €</th><th>Maksupäivä</th><th></th></tr>']
    for kt in reversed(L["kaudet"]):
        vali = _fi_vali(kt["alkupaiva"], kt["loppu"])
        linkki = (f'<br><a href="yhteistalous_lasku_{e(kt["loppu"])}.html" '
                  f'target="_blank" rel="noopener" class="pikkuteksti">🖨 avaa lasku</a>')
        # Pankkiirin kirjanpito näkee vain hänelle tulevat maksut. Jäsenten
        # keskinäiset siirrot näytetään tiedoksi, ettei lasku näytä
        # pienemmältä kuin lähetetty, mutta niitä ei odoteta eikä kuitata.
        muut = [x for x in kt.get("siirrot", []) if x["saaja"] != L["pankkiiri"]]
        muut_txt = ", ".join(f'{e(x["maksaja"])} → {e(x["saaja"])} {eur2(x["summa"])} €'
                             for x in muut)
        if not kt["saatavat"] and not muut:
            osat.append(f'<tr><td>{e(vali)}{linkki}</td><td colspan="6" '
                        f'class="pikkuteksti">suljettu ilman saatavia</td></tr>')
            continue
        if not kt["saatavat"]:
            osat.append(f'<tr><td>{e(vali)}{linkki}</td><td colspan="6" '
                        f'class="pikkuteksti">pankkiirille ei tule mitään; keskinäiset '
                        f'siirrot, joita ei seurata: {muut_txt}</td></tr>')
            continue
        eka = True
        for nm in sorted(kt["saatavat"], key=lambda x: -kt["saatavat"][x]):
            jaljella = kt["jaljella"].get(nm, 0.0)
            maksut = [m for m in kt["maksut"] if m["jasen"] == nm]
            # Summa kerrotaan vain kun maksu tuli osissa.
            mt = "<br>".join(_fi_pvm(m["pvm"]) + (f' {eur2(m["summa"])} €'
                             if len(maksut) > 1 or jaljella > 0.005 else "")
                             for m in maksut) or "—"
            tila = ('<span class="plus">maksettu ✓</span>' if jaljella <= 0.005
                    else '<span class="miinus">avoinna</span>')
            osat.append(f'<tr><td>{(e(vali) + linkki) if eka else ""}</td><td>{e(nm)}</td>'
                        f'<td class="num">{eur2(kt["saatavat"][nm])}</td>'
                        f'<td class="num">{eur2(kt["maksettu"].get(nm, 0.0))}</td>'
                        f'<td class="num">{eur2(max(jaljella, 0.0))}</td>'
                        f'<td class="pikkuteksti">{mt}</td><td>{tila}</td></tr>')
            eka = False
        if muut:
            osat.append(f'<tr><td></td><td colspan="6" class="pikkuteksti">lisäksi '
                        f'keskinäiset siirrot, joita ei seurata: {muut_txt}</td></tr>')
    osat.append("</table>")
    yli = sum(kt["auki"] for kt in L["kaudet"])
    if yli > 0.005:
        osat.append(f'<p class="pikkuteksti">Avoinna yhteensä {eur2(yli)} €. Maksu '
                    f'kuitataan vanhimmasta laskusta alkaen.</p>')
    else:
        osat.append('<p class="pikkuteksti">Kaikki lähetetyt laskut on maksettu.</p>')
    return "".join(osat)


def budjetti_osio(taulu, raamit, tyypit):
    """Kuluvan kuukauden budjettitilanne, sivun tärkeimmällä paikalla.

    Kuluva kuukausi eikä viimeisin täysi: budjetti on päätös siitä, mitä
    tässä kuussa vielä voi tehdä. Valmis kuukausi on historiaa, ja historian
    lukemiseen sivulla on jo omat taulukkonsa.

    Osittainen kuukausi tarvitsee mittatikun, joten palkissa on ohut merkki
    siinä kohtaa, mihin kulutus olisi ehtinyt tasaisella tahdilla. Ilman sitä
    "60 % käytetty" ei kerro mitään: kuun kolmantena se on hälytys ja
    kahdentenakymmenentenäkahdeksantena hyvä uutinen."""
    kuu = date.today().isoformat()[:7]
    e = html.escape
    if not raamit:
        return ('<section id="budjetti" class="budjetti tyhja">'
                '<h2>Kuukausibudjetti</h2>'
                '<p>Budjettia ei ole vielä asetettu. Rahaputki voi ehdottaa raamit '
                'viimeisten täysien kuukausien mediaanista — mediaani siksi, ettei '
                'yksi vuosilasku tai muutto nosta raamia pysyvästi.</p>'
                '<div class="rivi"><button type="button" id="nappi-budjetti" hidden>'
                'Alusta budjetti</button>'
                '<span class="pikkuteksti">Raamit tallentuvat tiedostoon '
                'asetukset/budjetti.csv, ja voit muokata niitä siellä vapaasti. '
                'Nappi näkyy selaa-tilassa (Aloita-kuvake).</span></div></section>')

    paiva = date.today().day
    _, paivia_kk = calendar.monthrange(date.today().year, date.today().month)
    tahti = paiva / paivia_kk

    rivit, yht_tot, yht_raami = [], 0.0, 0.0
    kohteet = [(k, taulu.get(k, {}).get(kuu, 0.0), raamit[k]) for k in raamit
               if tyypit.get(k, "meno") == "meno"]
    poikkeukset = raamipoikkeukset(kuu)
    for k, tot, raami in sorted(kohteet, key=lambda x: -x[2]):
        yht_tot += tot
        yht_raami += raami
        rivit.append(_budjettirivi(k, tot, raami, tahti,
                                   poikkeus=(k in poikkeukset)))
    ilman = [(k, taulu.get(k, {}).get(kuu, 0.0)) for k in taulu
             if k not in raamit and tyypit.get(k, "meno") == "meno"
             and taulu.get(k, {}).get(kuu, 0.0) > 0]
    lisa = ""
    if ilman:
        lisa = ('<p class="pikkuteksti bud-ilman">Ilman raamia tässä kuussa: '
                + ", ".join(
                    f'<span class="bud-vailla">'
                    f'<span class="klik" data-kat="{e(k)}">{e(k)}</span> '
                    f'{fmt_eur(v)} €'
                    f'<button type="button" class="bud-lisaa" data-bkat="{e(k)}" hidden '
                    f'title="anna kategorialle raami">+</button></span>'
                    for k, v in sorted(ilman, key=lambda x: -x[1])[:6])
                + (" …" if len(ilman) > 6 else "") + "</p>")
    return (f'<section id="budjetti" class="budjetti">'
            f'<h2>Kuukausibudjetti · {_kuunimi(kuu)}</h2>'
            f'<p class="budjetti-tahti">Kuukaudesta kulunut {paiva}/{paivia_kk} päivää '
            f'({tahti * 100:.0f} %). Ohut viiva palkissa on tasainen tahti.</p>'
            + "".join(rivit)
            + _budjettirivi("Kaikki yhteensä", yht_tot, yht_raami, tahti, yhteensa=True)
            + lisa + '</section>')


def _budjettirivi(nimi, tot, raami, tahti, yhteensa=False, poikkeus=False):
    """Yksi palkki lukuineen. Sentit pyöristetään pois: budjettia luetaan
    silmäyksellä, eikä 611,37 kerro enempää kuin 611.

    Raamin ylityttyä palkki on kokonaan viivoitettu — raami on käytetty
    loppuun, eikä osittain täysi palkki kertoisi sitä. Kuinka pahasti yli
    ollaan, lukee palkin vieressä kertoimena (+49 %, ×2,1): palkin pituudella
    sitä ei voi näyttää menettämättä rivien vertailtavuutta."""
    e = html.escape
    osuus = (tot / raami) if raami else 0.0
    yli = osuus > 1.0
    leveys = 100.0 if yli else max(min(osuus, 1.0), 0.0) * 100
    luokka = "yli" if yli else ("lahella" if osuus > tahti + 0.15 else "hyva")
    jaljella = raami - tot
    lopu = (f'<span class="miinus">yli {_e0(-jaljella)} €</span>' if jaljella < 0
            else f'<span class="plus">{_e0(jaljella)} € jäljellä</span>')
    merkki = (f'<span class="bud-kerroin">{_ylikerroin(osuus)}</span>' if yli else "")
    tahti_txt = (f'<i style="left:{tahti * 100:.1f}%"></i>' if 0 < tahti < 1 else "")
    poikkeus_txt = ('<span class="bud-poikkeus" title="tälle kuukaudelle asetettu '
                    'oma raami">·kk</span>' if poikkeus else "")
    muokkaa = ("" if yhteensa else
               f'<button type="button" class="bud-muokkaa" data-bkat="{e(nimi)}" hidden '
               f'title="muuta raamia tai poista budjetista">✎</button>')
    nimisolu = (f'<div class="bud-nimi">{e(nimi)}{poikkeus_txt}</div>' if yhteensa else
                f'<div class="bud-nimi klik" data-kat="{e(nimi)}" title="katso rivit">'
                f'{e(nimi)}{poikkeus_txt}</div>')
    return (f'<div class="bud-rivi{" yhteensa" if yhteensa else ""}" '
            f'data-bkat="{e(nimi)}" data-raami="{raami:g}">'
            + nimisolu
            + (f'<div class="bud-palkki"><span class="bud-tayte {luokka}" '
            f'style="width:{leveys:.1f}%"></span>{tahti_txt}</div>'
            f'<div class="bud-yli">{merkki}</div>'
            f'<div class="bud-luvut"><b class="{luokka}">{osuus * 100:.0f} %</b>'
            f'<span>{_e0(tot)} / {_e0(raami)} € · {lopu}</span></div>'
            f'<div class="bud-tyokalu">{muokkaa}</div></div>'))


def _ylikerroin(osuus):
    """Ylityksen suuruus lukuna: pienet lisäyksinä, isot kertoimina.
    149 % → +49 %, 205 % → ×2,1. Prosenttiluku yksin ei erota 205:tä 315:stä
    silmäyksellä, kerroin erottaa."""
    if osuus < 2.0:
        return f"+{(osuus - 1) * 100:.0f} %"
    return ("×" + f"{osuus:.1f}").replace(".", ",")


def _e0(v):
    """Euroa ilman sentteja, tuhaterottimena ohut väli."""
    return f"{round(v):,}".replace(",", "\u2009")


def _kuunimi(kuu):
    nimet = ["tammikuu", "helmikuu", "maaliskuu", "huhtikuu", "toukokuu", "kesäkuu",
             "heinäkuu", "elokuu", "syyskuu", "lokakuu", "marraskuu", "joulukuu"]
    try:
        v, k = kuu.split("-")
        return f"{nimet[int(k) - 1]} {v}"
    except (ValueError, IndexError):
        return kuu


def pankkiyhteydet_html(cfg):
    """Taulukko pankkiyhteyksien tilasta ja varoitusrivi, jos jokin kaipaa
    huomiota.

    Ilman tätä "ei tapahtumia" ja "yhteys katkennut" näyttävät samalta:
    molemmissa raportti vain lakkaa täyttymästä. Valtuutus vanhenee pankista
    riippuen 90–180 päivän välein, eikä siitä varoita kukaan.

    Sarakkeet on nimetty sen mukaan mitä niissä oikeasti on: "haettu" ilman
    kohdetta oli epäselvä, koska tapahtumat ja saldo haetaan eri hetkinä ja
    eri syistä."""
    tilit = ((cfg.get("pankkihaku") or {}).get("tilit") or [])
    tila = lue_pankkitila()
    if not tilit or not tila:
        return "", ""
    rivit, varoitukset = [], []
    for indeksi, t in enumerate(tilit):
        aid = str(t.get("account_id", ""))
        if _on_paikanpitaja(aid):
            continue
        tt = tila.get(aid, {})
        nimi = t.get("tili", "") or tt.get("tili", "")
        pankki = str(tt.get("pankki", "") or t.get("pankki", ""))

        # --- valtuutus ---
        paivia = _paivia_jaljella(tt.get("valtuutus_asti"))
        uusittava = False
        if tt.get("virhekoodi") in (401, 403):
            valtuutus, valt_luokka, uusittava = "ei kelpaa", "huono", True
        elif paivia is None:
            valtuutus, valt_luokka = "ei tiedossa", ""
        elif paivia < 0:
            valtuutus, valt_luokka, uusittava = f"vanhentui {tt['valtuutus_asti']}", "huono", True
        elif paivia <= 14:
            valtuutus, valt_luokka, uusittava = f"{paivia} pv jäljellä", "huono", True
        else:
            valtuutus, valt_luokka = f"{paivia} pv ({tt['valtuutus_asti']})", ""
        if uusittava:
            varoitukset.append(f"{nimi}: valtuutus {valtuutus}")
            valtuutus += (f' <a href="velho?pankki={html.escape(pankki, quote=True)}"'
                          f' class="uusilinkki">uusi</a>')

        # --- saldo ---
        saldo = tt.get("saldo")
        if isinstance(saldo, (int, float)):
            valuutta = str(tt.get("saldo_valuutta", "")) or "EUR"
            merkki = "€" if valuutta == "EUR" else html.escape(valuutta)
            # Varauksellinen saldo ei ole vertailukelpoinen kirjattujen rivien
            # kanssa; tähti kertoo sen siinä missä luku näkyy.
            tahti = "" if _vertailukelpoinen(tt.get("saldo_tyyppi")) else " *"
            saldoteksti = f'{fmt_eur(saldo)} {merkki}{tahti}'
            saldo_pvm = str(tt.get("saldo_haettu", ""))[:10] or "—"
        else:
            saldoteksti, saldo_pvm = "—", "—"

        # --- täsmäytys ---
        ero = tt.get("ankkuri_ero")
        if not isinstance(tt.get("ankkuri_saldo"), (int, float)):
            tasm, tasm_luokka = "ei täsmäytetty", ""
        elif ero:
            tasm, tasm_luokka = f'ero {fmt_eur(ero)} €', "huono"
        else:
            tasm, tasm_luokka = f'täsmäsi {tt.get("tasmaytetty", "")}', ""

        rivit.append(
            f'<tr data-tili-idx="{indeksi}">'
            f'<td>{html.escape(str(nimi))}</td>'
            f'<td>{html.escape(pankki)}</td>'
            f'<td>{html.escape(str(tt.get("haettu", "—")))}</td>'
            f'<td class="num">{saldoteksti}</td>'
            f'<td>{html.escape(saldo_pvm)}</td>'
            f'<td class="{valt_luokka}">{valtuutus}</td>'
            f'<td class="{tasm_luokka}">{html.escape(tasm)}'
            f'<button type="button" class="tasmnappi" hidden>Täsmäytä</button></td></tr>')
    if not rivit:
        return "", ""
    taulu = ('<h2>Pankkiyhteydet</h2>\n<div style="overflow-x:auto"><table>'
             '<tr><th>Tili</th><th>Pankki</th><th>Tapahtumat haettu</th>'
             '<th class="num">Saldo pankissa</th><th>Saldo haettu</th>'
             '<th>Valtuutus voimassa</th><th>Täsmäytys</th></tr>'
             + "".join(rivit) + '</table></div>\n'
             '<p class="pikkuteksti">Tapahtumat haetaan Hae pankkitapahtumat '
             '-napista, saldo vain Täsmäytä-napista — kumpikin kuluttaa yhden '
             'pankin neljästä vuorokausihausta. Täsmäytys vertaa saldoa '
             'kirjanpitoon ankkurista: hyväksytystä saldosta ja sen hetken '
             'pääkirjan summasta, jolloin jälkikäteen ilmestyvät takautuvat '
             'tapahtumat siirtävät odotusta oikein. Tähdellä (*) merkitty saldo '
             'sisältää odottavat korttivaraukset. Valtuutus uusitaan rivin omasta '
             '<em>uusi</em>-linkistä; uusiminen koskee koko pankkia, ei yksittäistä '
             'tiliä, eikä tilejä tarvitse liittää portaalissa uudelleen.</p>')
    varoitus = (f'<p class="huomio">⚠ Pankkiyhteys kaipaa huomiota — '
                f'{html.escape("; ".join(varoitukset))}.</p>') if varoitukset else ""
    return taulu, varoitus


def rakenna_raportit(ledger, cfg, kk=13, kirjoita_sivu=True):
    """Rakentaa raportit ja palauttaa raporttisivun HTML:n.

    kirjoita_sivu=False jättää raportti.html:n levylle kirjoittamatta. Sitä
    käyttää selaa-tila, joka rakentaa sivun joka pyynnöllä: kirjoitus tarkoittaa
    pilvikansiossa lähes megatavun latausta jokaisesta sivunlatauksesta, eikä
    kukaan lue sitä tiedostoa juuri silloin. Tiedosto syntyy ajossa (aja,
    raportti), jolloin se on olemassa myös ilman palvelinta."""
    RAPORTIT.mkdir(exist_ok=True)
    kuukaudet, taulu, tulot, menot = koosta(ledger, cfg)
    kaikki_kk = list(kuukaudet)
    if kk and len(kuukaudet) > kk:
        kuukaudet = kuukaudet[-kk:]
    tyypit = cfg["kategoriat"]
    menokat = [k for k in taulu if tyypit.get(k, "meno") == "meno"]
    menokat.sort(key=lambda k: -sum(taulu[k][m] for m in kuukaudet))
    tulokat = [k for k in taulu if tyypit.get(k) == "tulo"]
    raamit = lue_budjetti(date.today().isoformat()[:7])

    # --- koko historian koonti: yhteensä + keskim./kk + keskim./v ---
    tanaan_kk = date.today().isoformat()[:7]
    taydet = [m for m in kaikki_kk if m < tanaan_kk] or list(kaikki_kk)
    n_kk = len(taydet)
    tayset = set(taydet)
    menokat_koko = sorted((kx for kx in taulu if tyypit.get(kx, "meno") == "meno"),
                          key=lambda kx: -sum(taulu[kx].values()))

    def rivi_koonti(nimi, sarja_kk, yht, tyyppi):
        arvot = [sarja_kk.get(m, 0.0) for m in taydet]
        ka = sum(arvot) / n_kk if n_kk else 0.0
        med = statistics.median(arvot) if arvot else 0.0
        delta = _trendi3(arvot)
        hyva = None if delta is None else (delta > 0 if tyyppi == "tulo" else delta < 0)
        return {"nimi": nimi, "yht": yht, "ka": ka, "kav": ka * 12, "med": med,
                "delta": delta, "hyva": hyva, "spark": _spark(arvot)}

    koonti = [rivi_koonti(kx, taulu[kx], sum(taulu[kx].values()), tyypit.get(kx, "meno"))
              for kx in menokat_koko + tulokat]
    m_yht, t_yht = sum(menot.values()), sum(tulot.values())
    saasto_kk = {m: tulot.get(m, 0.0) - menot.get(m, 0.0) for m in taydet}
    koonti_summat = [rivi_koonti("Menot yhteensä", menot, m_yht, "meno"),
                     rivi_koonti("Tulot yhteensä", tulot, t_yht, "tulo"),
                     rivi_koonti("Säästö", saasto_kk, t_yht - m_yht, "tulo")]
    jakso = (min(r["pvm"] for r in ledger), max(r["pvm"] for r in ledger)) if ledger else ("", "")
    with open(RAPORTIT / "yhteenveto_koko.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Kategoria", "Yhteensä", "Keskim./kk", "Mediaani/kk", "Keskim./v",
                    "Trendi 3kk vs ed. 3kk (€/kk)"])
        for r in koonti + koonti_summat:
            w.writerow([r["nimi"], fmt_eur(r["yht"]), fmt_eur(r["ka"]), fmt_eur(r["med"]),
                        fmt_eur(r["kav"]), "" if r["delta"] is None else f"{r['delta']:+.0f}".replace(".", ",")])

    # --- yhteenveto_kk.csv (liitä sellaisenaan Google Sheetsiin) ---
    with open(RAPORTIT / "yhteenveto_kk.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Kategoria"] + kuukaudet)
        for k in menokat:
            w.writerow([k] + [fmt_eur(taulu[k][m]) if taulu[k][m] else "" for m in kuukaudet])
        w.writerow(["MENOT YHT"] + [fmt_eur(menot[m]) for m in kuukaudet])
        for k in tulokat:
            w.writerow([k] + [fmt_eur(taulu[k][m]) if taulu[k][m] else "" for m in kuukaudet])
        w.writerow(["TULOT YHT"] + [fmt_eur(tulot[m]) for m in kuukaudet])
        w.writerow(["Säästö €"] + [fmt_eur(tulot[m] - menot[m]) for m in kuukaudet])
        w.writerow(["Säästö %"] + [f"{(tulot[m] - menot[m]) / tulot[m] * 100:.1f}".replace(".", ",")
                                   if tulot[m] > 0 else "" for m in kuukaudet])
    sivu = tee_html(cfg, kuukaudet, taulu, tulot, menot, menokat, tulokat, raamit,
                    ledger, koonti, koonti_summat, jakso, n_kk, kaikki_kk, tyypit)
    if kirjoita_sivu:
        (RAPORTIT / "raportti.html").write_text(sivu, encoding="utf-8")
    return sivu


def tee_html(cfg, kuukaudet, taulu, tulot, menot, menokat, tulokat, raamit, ledger,
             koonti, koonti_summat, jakso, n_kk, kaikki_kk, tyypit):
    e = html.escape
    tanaan = date.today().isoformat()[:7]
    taydet = [m for m in kuukaudet if m < tanaan]
    kohde = taydet[-1] if taydet else (kuukaudet[-1] if kuukaudet else None)

    # --- porautumisdata: kategoria -> kk -> [pvm, summa(näyttö), saaja, tarkenne, tili] ---
    naytto = {}
    for r in ledger:
        kat = r["kategoria"]
        ty = tyypit.get(kat, "meno")
        s = float(r["summa"])
        if ty == "pois":
            disp = round(s, 2)  # siirrot raakamerkillä: negatiivinen = rahaa lähti
        else:
            disp = round(-s if ty == "meno" else s, 2)
        teksti = r["saaja"] or r["selite"][:60]
        naytto.setdefault(kat, {}).setdefault(r["pvm"][:7], []).append(
            [r["pvm"], disp, teksti, r.get("tarkenne", "").lower(), r["tili"], r["id"],
             r.get("peruste", ""), siisti(r["selite"])[:220], r.get("tila", "")])
    for kat in naytto.values():
        for lista in kat.values():
            lista.sort(key=lambda x: x[0], reverse=True)
    data_js = json.dumps({"kk": kaikki_kk, "kat": naytto}, ensure_ascii=False,
                         separators=(",", ":")).replace("</", "<\\/")
    def _aakkoset(tyyppi):
        return sorted((k for k, ty in tyypit.items() if ty == tyyppi and k != "TARKISTA"),
                      key=str.lower)
    kat_js = json.dumps({"menot": _aakkoset("meno"), "tulot": _aakkoset("tulo"),
                         "pois": _aakkoset("pois") + ["TARKISTA"]}, ensure_ascii=False)
    tarkenteet_js = json.dumps(sorted({r.get("tarkenne", "").lower() for r in ledger} - {""}), ensure_ascii=False)
    tark_kat = {}
    for r in ledger:
        t = r.get("tarkenne", "").lower()
        if t:
            tark_kat.setdefault(r["kategoria"], set()).add(t)
    tarkkat_js = json.dumps({k: sorted(v) for k, v in tark_kat.items()}, ensure_ascii=False)
    ehdot_map = {}
    for s_ in lue_saannot_raaka():
        ehdot_map.setdefault(normalisoi(s_["malli"]), []).append(
            (s_.get("ehto", ""), s_.get("kategoria", "")))
    saantoehdot_js = json.dumps(
        {m: "; ".join((e or "ei ehtoa") + " → " + k for e, k in v)
         for m, v in ehdot_map.items() if any(e for e, _ in v)}, ensure_ascii=False)
    # Rivin §-merkistä pääsee muokkaamaan juuri sitä sääntöä, joka rivin
    # luokitteli — siihen tarvitaan mallin lisäksi kategoria ja ehto.
    saantotiedot = {}
    for s_ in lue_saannot_raaka():
        saantotiedot.setdefault(normalisoi(s_["malli"]),
                                {"malli": s_["malli"], "kategoria": s_.get("kategoria", ""),
                                 "ehto": s_.get("ehto", "")})
    saantotiedot_js = json.dumps(saantotiedot, ensure_ascii=False)

    # --- ylägraafi: tulot ja menot per kk ---
    maksimi = max([menot[m] for m in kuukaudet] + [tulot[m] for m in kuukaudet] + [1])
    W, H, POHJA = 900, 260, 220
    lev = W / max(len(kuukaudet), 1)
    palkit = []
    for i, m in enumerate(kuukaudet):
        x = i * lev
        mh = menot[m] / maksimi * (POHJA - 20)
        th = tulot[m] / maksimi * (POHJA - 20)
        palkit.append(
            f'<rect data-laji="tulot" data-kkm="{m}" style="cursor:pointer" '
            f'x="{x + lev * 0.14:.1f}" y="{POHJA - th:.1f}" width="{lev * 0.3:.1f}" height="{th:.1f}" '
            f'fill="#2e7d5b"><title>{m} tulot {fmt_eur(tulot[m])} € — klikkaa avataksesi</title></rect>'
            f'<rect data-laji="menot" data-kkm="{m}" style="cursor:pointer" '
            f'x="{x + lev * 0.5:.1f}" y="{POHJA - mh:.1f}" width="{lev * 0.3:.1f}" height="{mh:.1f}" '
            f'fill="#b3502d"><title>{m} menot {fmt_eur(menot[m])} € — klikkaa avataksesi</title></rect>'
            f'<text x="{x + lev / 2:.1f}" y="{POHJA + 16}" text-anchor="middle" class="aks">{m[5:]}/{m[2:4]}</text>'
        )
        saasto = tulot[m] - menot[m]
        if tulot[m] > 0:
            palkit.append(f'<text x="{x + lev / 2:.1f}" y="{POHJA + 32}" text-anchor="middle" '
                          f'class="aks {"plus" if saasto >= 0 else "miinus"}">{saasto / tulot[m] * 100:+.0f}%</text>')
    ma_menot = _liukuva3([menot[m] for m in kuukaudet])
    ma_pisteet = " ".join(f"{i * lev + lev * 0.65:.1f},{POHJA - v / maksimi * (POHJA - 20):.1f}"
                          for i, v in enumerate(ma_menot) if v is not None)
    ma_viiva = (f'<polyline points="{ma_pisteet}" fill="none" stroke="#26241f" stroke-width="2"/>'
                if ma_pisteet else "")
    kaavio = (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Tulot ja menot kuukausittain">'
              f'<line x1="0" y1="{POHJA}" x2="{W}" y2="{POHJA}" stroke="#8a857c" stroke-width="1"/>'
              + "".join(palkit) + ma_viiva + "</svg>")

    def kat_attr(nimi, mkk=None):
        if nimi not in naytto:
            return ""
        lisa = f' data-kk="{mkk}"' if mkk else ""
        return f' class="klik" data-kat="{e(nimi)}"{lisa}'

    # --- koko historian koonti ---
    def koonti_rivi(r, luokka=""):
        if r["delta"] is None:
            trendi = '<td class="num">–</td>'
        else:
            vari = "" if r["hyva"] is None else (" plus" if r["hyva"] else " miinus")
            nuoli = "↘" if r["delta"] < -1 else ("↗" if r["delta"] > 1 else "→")
            trendi = f'<td class="num{vari}">{nuoli} {r["delta"]:+.0f}</td>'.replace(".", ",")
        attr = kat_attr(r["nimi"]) if not luokka else ""
        return (f'<tr class="{luokka}"><td{attr}>{e(r["nimi"])}</td><td class="spark">{r["spark"]}</td>'
                f'<td class="num">{fmt_eur(r["yht"])}</td><td class="num">{fmt_eur(r["ka"])}</td>'
                f'<td class="num">{fmt_eur(r["med"])}</td><td class="num">{fmt_eur(r["kav"])}</td>{trendi}</tr>')

    koonti_html = "".join(koonti_rivi(r) for r in koonti)
    koonti_html += "".join(koonti_rivi(r, "summa") for r in koonti_summat)
    t_yht_kaikki = sum(tulot.values())
    saasto_rivi = ""
    if t_yht_kaikki > 0:
        saasto_rivi = ("Säästöaste koko jaksolta " +
                       f"{(1 - sum(menot.values()) / t_yht_kaikki) * 100:.1f}".replace(".", ",") + " %. ")

    # --- kohdekuukauden budjettivertailu ---
    rivit_html = []
    if kohde:
        for k in menokat:
            tot = taulu[k][kohde]
            raami = raamit.get(k)
            if not tot and not raami:
                continue
            if raami:
                osuus = min(tot / raami, 1.5) if raami else 0
                palkki = (f'<div class="palkki"><div class="taytto {"yli" if tot > raami else ""}" '
                          f'style="width:{osuus / 1.5 * 100:.0f}%"></div><i style="left:{100 / 1.5:.1f}%"></i></div>')
                erotus = f'<td class="num {"plus" if raami - tot >= 0 else "miinus"}">{fmt_eur(raami - tot)}</td>'
                raami_s = f'<td class="num">{fmt_eur(raami)}</td>'
                pros = f'<td class="num {"miinus" if tot > raami else ""}">{tot / raami * 100:.0f} %</td>'
            else:
                palkki, erotus, raami_s = '<div class="palkki tyhja"></div>', '<td class="num">–</td>', '<td class="num">–</td>'
                pros = '<td class="num">–</td>'
            rivit_html.append(f'<tr><td{kat_attr(k, kohde)}>{e(k)}</td><td class="num">{fmt_eur(tot)}</td>{raami_s}{erotus}'
                              f'{pros}<td>{palkki}</td></tr>')

    budjetti_html = budjetti_osio(taulu, raamit, tyypit)

    # --- kertyvät erät: vuosilaskut ja muut kertasummat, joita säästetään kokoon ---
    kertyva_rivit = []
    for kohta in lue_kertyvat():
        tila = kertyva_laske(kohta)
        palkki = (f'<div class="palkki"><div class="taytto" '
                  f'style="width:{min(tila["osuus"], 1.0) * 100:.0f}%"></div></div>')
        if tila["per_kk"] is None:
            kk_s = '<td class="num">–</td>'
            era_s = '<td class="pikkuteksti">ei eräpäivää</td>'
        else:
            kk_s = f'<td class="num"><b>{fmt_eur(tila["per_kk"])}</b></td>'
            d = tila["erap"]
            era_txt = f"{d.day}.{d.month}.{d.year}"
            era_s = (f'<td class="miinus">{era_txt} (mennyt)</td>' if tila["myohassa"]
                     else f'<td>{era_txt} <span class="pikkuteksti">'
                          f'({tila["kk_jaljella"]} kk)</span></td>')
        kertyva_rivit.append(
            f'<tr><td>{e(kohta["nimi"])}</td><td class="num">{fmt_eur(kohta["tavoite"])}</td>'
            f'<td class="num">{fmt_eur(kohta["kertynyt"])}</td>'
            f'<td class="num">{tila["osuus"] * 100:.0f} %</td>'
            f'<td class="num">{fmt_eur(tila["puuttuu"])}</td>{kk_s}{era_s}'
            f'<td>{palkki}</td></tr>')
    kertyvat_html = ""
    if kertyva_rivit:
        kertyvat_html = (
            '<h2>Kertyvät erät <span class="pikkuteksti">(vuosilaskut, matkat, '
            'isot hankinnat)</span></h2>'
            '<div style="overflow-x:auto"><table>'
            '<tr><th>Erä</th><th>Tavoite €</th><th>Kertynyt €</th><th>%</th>'
            '<th>Puuttuu €</th><th>Siirrä €/kk</th><th>Eräpäivä</th><th></th></tr>'
            + "".join(kertyva_rivit) + '</table></div>'
            '<p class="pikkuteksti">Raha ei liiku minnekään — tämä on korvamerkintä. '
            'Siirrä €/kk kertoo, paljonko kuussa pitää panna sivuun, jotta tavoite '
            'täyttyy eräpäivään mennessä. Rivi tiedostoon asetukset/budjetti.csv: '
            '<code>kategoria;kk_raami;tavoite;erapaiva;kertynyt</code> — esimerkiksi '
            '<code>Autovakuutus;;969;2027-04-01;240</code>. Kertynyt-sarake on omissa '
            'käsissäsi: jos pidät summan omalla tilillä tai pocketissa, kirjaa sen saldo '
            'siihen. Nämä eivät ole odottavia korttivarauksia — ne näkyvät pääkirjassa '
            'omilla riveillään.</p>')

    # --- kategoriat × kuukaudet -matriisi (klikattavat solut) ---
    def matriisirivi(nimi, arvot, luokka="", klik=False):
        solut = []
        for a, mkk in zip(arvot, kuukaudet):
            attr = kat_attr(nimi, mkk) if (klik and a) else ' class="num"'
            if klik and a:
                attr = attr.replace('class="klik"', 'class="klik num"')
            solut.append(f'<td{attr}>{fmt_eur(a) if a else ""}</td>')
        nimi_attr = kat_attr(nimi) if klik else ""
        return f'<tr class="{luokka}"><td{nimi_attr}>{e(nimi)}</td>{"".join(solut)}</tr>'

    matriisi = [f'<tr><th>Kategoria</th>{"".join(f"<th>{m[5:]}/{m[2:4]}</th>" for m in kuukaudet)}</tr>']
    matriisi += [matriisirivi(k, [taulu[k][m] for m in kuukaudet], klik=True) for k in menokat]
    matriisi.append(matriisirivi("Menot yhteensä", [menot[m] for m in kuukaudet], "summa"))
    matriisi += [matriisirivi(k, [taulu[k][m] for m in kuukaudet], klik=True) for k in tulokat]
    matriisi.append(matriisirivi("Tulot yhteensä", [tulot[m] for m in kuukaudet], "summa"))
    matriisi.append(matriisirivi("Säästö €", [tulot[m] - menot[m] for m in kuukaudet], "summa"))

    saannot_raaka = lue_saannot_raaka()
    saanto_n = len(saannot_raaka)
    kaytto = Counter(r.get("peruste", "") for r in ledger)
    tekstit = [(normalisoi(f"{r['saaja']} {r['selite']}"), float(r["summa"])) for r in ledger]

    def _osumia(s):
        try:
            t = _saanto_tuple(s["malli"], "x", s["ehto"])
        except re.error:
            return "–"
        return sum(1 for tx, sm in tekstit
                   if (t[1].search(tx) if t[0] == "re" else t[1] in tx) and _ehto_ok(t[3], sm))

    olympos_html = olympos_osio(ledger, cfg)
    for _k in (lue_olympos().get("kaudet") or []):
        if not (_k.get("alku") and _k.get("loppu")):
            continue
        turvakirjoita(RAPORTIT / f"yhteistalous_lasku_{_k['loppu']}.html",
                      olympos_erittely_html(ledger, _k["alku"], _k["loppu"],
                                            kauden_alkupaiva(_k)))
    with open(RAPORTIT / "yhteistalous_erittely.html", "w", encoding="utf-8") as f_oe:
        f_oe.write(olympos_erittely_html(ledger))
    # Säännön tiedot kerran rivillä, ei jokaisessa linkissä: seitsemän linkkiä
    # × kolme data-attribuuttia teki 280 säännöstä 325 kilotavua, eli kolmasosan
    # koko sivusta. JS lukee ne nyt riviltä (closest('tr')).
    saannot_html = "".join(
        f'<tr class="saantorivi" data-malli="{e(s["malli"])}" '
        f'data-kategoria="{e(s["kategoria"])}" data-ehto="{e(s["ehto"])}" '
        f'data-n="{kaytto.get("sääntö: " + normalisoi(s["malli"]), 0)}">'
        f'<td class="num"><a href="#" class="saantosija" '
        f'title="klikkaa: siirrä numeroituun sijaintiin">{i}</a></td>'
        f'<td>{e(s["malli"])}</td><td>{e(s["kategoria"])}</td>'
        f'<td>{e(s["ehto"])}</td><td class="num">{_osumia(s)}</td>'
        f'<td class="num">{kaytto.get("sääntö: " + normalisoi(s["malli"]), 0) or ""}</td>'
        f'<td><a href="#" class="saantopoisto">poista</a> · '
        f'<a href="#" class="saantomuokkaus">muokkaa</a> · '
        f'<a href="#" class="saantosiirto" data-suunta="-1" title="askel ylös">↑</a>'
        f'<a href="#" class="saantosiirto" data-suunta="1" title="askel alas">↓</a>'
        f'<a href="#" class="saantosiirto" data-suunta="alkuun" title="siirrä ylimmäksi">⤒</a>'
        f'<a href="#" class="saantosiirto" data-suunta="loppuun" title="siirrä alimmaksi">⤓</a>'
        f'</td></tr>'
        for i, s in enumerate(saannot_raaka, 1))
    avoimia = sum(1 for r in ledger if r["kategoria"] == "TARKISTA")
    # --- saldot & kulukatsaus ---
    saatava_kat = list(dict.fromkeys(
        [k for k, t in tyypit.items()
         if t == "pois" and k not in ("Siirto", "Sijoitukset", "Luoton lyhennys")]
        + (["Laina"] if "Laina" in tyypit else [])))
    saldo_rivit = []
    tasatut_rivit = []
    for k in saatava_kat:
        ryhmat = defaultdict(lambda: [0.0, 0])
        for r in ledger:
            if r["kategoria"] == k:
                g = ryhmat[r.get("tarkenne", "")]
                g[0] += float(r["summa"])
                g[1] += 1
        for tark, (netto, n) in sorted(ryhmat.items()):
            nimi = f"{k} · {tark}" if tark else k
            if netto < -1:
                teksti = f"avointa saatavaa {fmt_eur(-netto)} €"
            elif netto > 1:
                teksti = f"saldo +{fmt_eur(netto)} € (saatu enemmän kuin maksettu)"
            elif n >= 2:
                tasatut_rivit.append(f'<tr><td><a href="#" class="klik" data-kat="{e(k)}">{e(nimi)}</a></td>'
                                     f'<td>✓ tasan — maksettu takaisin</td></tr>')
                continue
            else:
                continue
            saldo_rivit.append(f'<tr><td><a href="#" class="klik" data-kat="{e(k)}">{e(nimi)}</a></td>'
                               f'<td>{teksti}</td></tr>')
    def _seuraava_era(paiva):
        tanaan = date.today()
        if paiva == "loppu":
            viim = calendar.monthrange(tanaan.year, tanaan.month)[1]
            if tanaan.day <= viim:
                d = date(tanaan.year, tanaan.month, viim)
            else:
                v, k2 = (tanaan.year + 1, 1) if tanaan.month == 12 else (tanaan.year, tanaan.month + 1)
                d = date(v, k2, calendar.monthrange(v, k2)[1])
        else:
            if tanaan.day <= paiva:
                d = date(tanaan.year, tanaan.month, paiva)
            else:
                v, k2 = (tanaan.year + 1, 1) if tanaan.month == 12 else (tanaan.year, tanaan.month + 1)
                d = date(v, k2, paiva)
        return f"{d.day}.{d.month}."

    def _erapaivavihje(spec, velka):
        """Eräpäivä ja minimierä vain jos kortin ehdot tiedetään. Tuntemattomalle
        kortille arvattu eräpäivä olisi väärää tietoa oikean näköisessä muodossa."""
        if not spec.get("era_paiva"):
            return ""
        minimi = velka * (spec.get("minimi_pct") or 2) / 100
        return (f" · seuraava eräpäivä ~{_seuraava_era(spec['era_paiva'])} "
                f"(minimierä ~{fmt_eur(max(30.0, minimi))} €)")

    # Korttirivi tulee vain kortista, jolla on rivejä tässä pääkirjassa. Kiinteä
    # korttilista kertoi jokaiselle käyttäjälle, että kaksi koodissa sattunutta
    # korttia täsmäävät — myös sellaiselle, jolla ei ole kumpaakaan korttia.
    kortit = korttien_speksit(ledger, cfg)
    pankkisaldot = {str(t["tili"]): float(t["saldo"]) for t in lue_pankkitila().values()
                    if t.get("tili") and isinstance(t.get("saldo"), (int, float))}
    for nimi, (maksut, tuodut) in kortti_summat(ledger, kortit).items():
        spec = kortit[nimi]
        ostot = sum(t[1] for t in tuodut.values())
        saldo = pankkisaldot.get(nimi)
        if saldo is not None:
            # Pankin oma saldo kertoo velan tarkemmin kuin maksujen ja ostojen
            # erotus: se ei ole kiinni siitä, tunnistetaanko laskun maksu
            # tiliotteelta, eikä laske samaa maksua kahdesti silloin kun
            # lyhennys näkyy sekä maksavalla tilillä että kortilla.
            if saldo < -5:
                teksti = f"avointa korttivelkaa {fmt_eur(-saldo)} €{_erapaivavihje(spec, -saldo)}"
            elif saldo > 5:
                teksti = f"saldo +{fmt_eur(saldo)} € (maksettu etukäteen)"
            else:
                teksti = "✓ ei avointa velkaa"
        elif maksut:
            ero = round(sum(maksut.values()) - ostot, 2)
            if ero < -5:
                teksti = f"avointa korttivelkaa ~{fmt_eur(-ero)} €{_erapaivavihje(spec, -ero)}"
            elif ero > 5:
                teksti = f"täsmäytysvakio +{fmt_eur(ero)} € (rajapäivä/ennakot)"
            else:
                teksti = "✓ maksut ja ostot täsmäävät"
        elif ostot > 5:
            teksti = (f"ostoja {fmt_eur(ostot)} € — laskun maksua ei tunnisteta tiliotteelta, "
                      f"joten avointa velkaa ei voi tästä laskea. Yhdistä kortti pankkiin, "
                      f"niin saldo kertoo sen.")
        else:
            continue
        saldo_rivit.append(f'<tr><td>{e(nimi)}</td><td>{teksti}</td></tr>')

    korko_kaikki = korko_viim3 = 0.0
    raja3 = sorted({r["pvm"][:7] for r in ledger})[-3:]
    for r in ledger:
        t = normalisoi(f"{r['saaja']} {r['selite']}")
        if r["tili"] in kortit and ("korko" in t or "tilinhoito" in t):
            korko_kaikki += -float(r["summa"])
            if r["pvm"][:7] in raja3:
                korko_viim3 += -float(r["summa"])
    til_kk = defaultdict(float)
    til_saajat = Counter()
    for r in ledger:
        if r["kategoria"] == "Tilaukset & liittymät":
            til_kk[r["pvm"][:7]] += -float(r["summa"])
            til_saajat[r["saaja"][:24]] += -float(r["summa"])
    til_taso = (sum(til_kk.values()) / len(til_kk)) if til_kk else 0.0
    vinkit = []
    if korko_kaikki > 1:
        vinkit.append(f"Luottokulut (korot + tilinhoidot) yhteensä {fmt_eur(korko_kaikki)} €, "
                      f"viim. 3 kk tasolla ~{fmt_eur(korko_viim3 / 3)} €/kk — "
                      f"poistuu kokonaan kuittaamalla avoimen korttisaldon.")
    til_lkm = Counter()
    for r in ledger:
        if r["kategoria"] == "Tilaukset & liittymät":
            til_lkm[r["saaja"][:24]] += 1
    if til_taso > 1:
        isoimmat = ", ".join(f"{n} ({fmt_eur(s / max(1, len(til_kk)))} €/kk)"
                             for n, s in til_saajat.most_common(3))
        vinkit.append(f"Tilaukset & liittymät ~{fmt_eur(til_taso)} €/kk — suurimmat: {isoimmat}.")
    til_lista = ""
    if til_saajat:
        kkia = max(1, len(til_kk))
        rivit_t = []
        for n, s in til_saajat.most_common():
            krt = til_lkm[n]
            if krt >= kkia - 2 and kkia >= 4:
                kuvaus = f"{fmt_eur(s / kkia)} €/kk"
            elif krt <= 2 and s > 20:
                kuvaus = f"vuosittainen ~{fmt_eur(s)} €/v"
            else:
                kuvaus = f"{fmt_eur(s)} € / {krt} krt"
            rivit_t.append(f'<tr><td>{e(n)}</td><td class="num">{fmt_eur(s)}</td>'
                           f'<td>{kuvaus}</td></tr>')
        til_lista = (f'<details class="pikkuteksti"><summary>kaikki tilaukset '
                     f'({len(til_saajat)} kpl · {fmt_eur(sum(til_saajat.values()))} € jaksolla) '
                     f'— vuositilaukset tunnistettu rytmistä</summary>'
                     f'<table><tr><th>Saaja</th><th>Yht €</th><th>Rytmi</th></tr>'
                     + "".join(rivit_t) + '</table></details>')
    tasatut_html = ""
    if tasatut_rivit:
        tasatut_html = (f'<details class="pikkuteksti"><summary>✓ tasatut lainat ja saatavat '
                        f'({len(tasatut_rivit)})</summary><table>'
                        + "".join(tasatut_rivit) + '</table></details>')
    saldot_html = ""
    if saldo_rivit or vinkit or tasatut_rivit:
        saldot_html = ('<h2>Saldot & kulukatsaus</h2><table>'
                       '<tr><th>Kohde</th><th>Tilanne</th></tr>'
                       + "".join(saldo_rivit) + '</table>'
                       + tasatut_html
                       + "".join(f'<p class="pikkuteksti">\U0001f4a1 {v}</p>' for v in vinkit)
                       + til_lista)

    huomio = (f'<p class="huomio">⚠ {avoimia} tapahtumaa luokittelematta (kategoria TARKISTA) — '
              f'luvut tarkentuvat kun täytät tarkistettavat.csv ja ajat <code>opi</code>.</p>') if avoimia else ""
    yhteydet_html, yhteysvaroitus = pankkiyhteydet_html(cfg)
    netto_html = netto_osio_html(cfg)
    # Ilman pankkiyhteyttä haku ei voi tehdä mitään järkevää, joten nappi on
    # pois käytöstä ja kertoo miksi. Vaihtoehto olisi nappi, joka näyttää
    # toimivalta ja tulostaa sitten kuivaharjoittelun.
    on_pankkitileja = any(not _on_paikanpitaja(t.get("account_id"))
                          for t in ((cfg.get("pankkihaku") or {}).get("tilit") or []))
    hae_pois = ("" if on_pankkitileja else
                ' disabled class="pois" title="Yhdistä ensin pankkeihin — '
                'ilman pankkiyhteyttä ei ole mistä hakea"')
    huomio = yhteysvaroitus + epaillyt_html() + huomio
    varausrivit = [r for r in ledger if r.get("tila") == VARAUS]
    if varausrivit:
        v_summa = sum(-float(r["summa"]) for r in varausrivit)
        summa_txt = f"{v_summa:,.2f}".replace(",", " ").replace(".", ",")
        huomio += (f'<p class="huomio varaushuomio">⏳ {len(varausrivit)} odottavaa '
                   f'veloitusta ({summa_txt} €) on mukana luvuissa. Pankki ei ole '
                   f'vielä kirjannut niitä: summa tai päivä voi muuttua, ja veloitus voi '
                   f'myös raueta. Jokainen <code>hae</code> päivittää ne.</p>')

    skripti = """
<script>
const DATA=__DATA__;
const KAT=__KAT__;
const TARKENTEET=__TARKENTEET__;
const TARKKAT=__TARKKAT__;
const SAANTOEHDOT=__SAANTOEHDOT__;
const SAANTOTIEDOT=__SAANTOTIEDOT__;
let SF_KORVAA=null;
// ---- Tutki-graafi: kk × kategoria × tarkenne, koottu DATA.kat-riveistä ----
const TUTKI={valitut:[], varit:{}, tila:'stacked'};
const TUTKIVARIT=['#c0532b','#2e7d5b','#3a6ea5','#9a6b2f','#7d4f9c','#b5893a','#4a8a8a',
  '#a8476b','#5f7d3a','#8a5a3c','#d08a2e','#556b8d','#6b8e4e','#a05a7a','#3f7a6b','#8d6a9c'];
function tutkiVari(avain){
  if(!TUTKI.varit[avain]){
    TUTKI.varit[avain]=TUTKIVARIT[Object.keys(TUTKI.varit).length % TUTKIVARIT.length];
  }
  return TUTKI.varit[avain];
}
function tutkiSarja(avain){
  // avain = "Kategoria" tai "Kategoria \u203a tarkenne"
  const osat=avain.split(' \u203a ');
  const kat=osat[0], tark=osat.length>1?osat[1]:null;
  // Jos koko kategoria on valittu JA sen tarkenteita on erikseen valittu,
  // vähennä ne pois kategoriapalkista — muuten osa laskettaisiin kahdesti.
  let poisTark=null;
  if(tark===null){
    poisTark={};
    TUTKI.valitut.forEach(function(v){
      const o=v.split(' \u203a ');
      if(o.length>1 && o[0]===kat){ poisTark[o[1]]=1; }
    });
  }
  const perKk={};
  const kdata=(DATA.kat||{})[kat]||{};
  for(const kk in kdata){
    let summa=0;
    for(const rivi of kdata[kk]){
      const rtark=(rivi[3]||'');
      if(tark===null){
        if(poisTark[rtark]) continue;   // tämä tarkenne on jo omana sarjanaan
        summa+=Math.abs(rivi[1]);
      }else if(rtark===tark){
        summa+=Math.abs(rivi[1]);
      }
    }
    if(summa) perKk[kk]=summa;
  }
  return perKk;
}
function tutkiOnkoOsittainen(avain){
  // tosi, jos tämä on kategoria jonka tarkenteita on erikseen valittu (= "muut"-jäännös)
  if(avain.indexOf(' \u203a ')>=0) return false;
  return TUTKI.valitut.some(function(v){
    const o=v.split(' \u203a '); return o.length>1 && o[0]===avain;
  });
}
function tutkiPiirra(){
  const svgHolder=document.getElementById('tutki-svg');
  const leg=document.getElementById('tutki-legenda');
  if(!TUTKI.valitut.length){
    svgHolder.innerHTML='<p class="pikkuteksti">Valitse vasemmalta kategorioita tai tarkenteita.</p>';
    leg.innerHTML=''; return;
  }
  const kuut=DATA.kk||[];
  const sarjat=TUTKI.valitut.map(function(av){
    return {avain:av, vari:tutkiVari(av), data:tutkiSarja(av)};
  });
  // maksimi: stacked = pinon summa, grouped = yksittäinen
  let maksimi=1;
  for(const kk of kuut){
    if(TUTKI.tila==='stacked'){
      let s=0; sarjat.forEach(function(sr){s+=sr.data[kk]||0;});
      if(s>maksimi)maksimi=s;
    }else{
      sarjat.forEach(function(sr){ if((sr.data[kk]||0)>maksimi)maksimi=sr.data[kk]||0; });
    }
  }
  const W=900,H=300,POHJA=250,VASEN=4;
  const lev=(W-VASEN)/Math.max(kuut.length,1);
  let parts=['<svg viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Kategoriat kuukausittain">'];
  parts.push('<line x1="0" y1="'+POHJA+'" x2="'+W+'" y2="'+POHJA+'" stroke="#8a857c"/>');
  kuut.forEach(function(kk,i){
    const x0=VASEN+i*lev;
    if(TUTKI.tila==='stacked'){
      let y=POHJA;
      sarjat.forEach(function(sr){
        const v=sr.data[kk]||0; if(!v)return;
        const h=v/maksimi*(POHJA-20);
        parts.push('<rect x="'+(x0+lev*0.15).toFixed(1)+'" y="'+(y-h).toFixed(1)+
          '" width="'+(lev*0.7).toFixed(1)+'" height="'+h.toFixed(1)+'" fill="'+sr.vari+
          '"><title>'+esc(kk)+' · '+esc(sr.avain)+': '+eur(v)+' \u20ac</title></rect>');
        y-=h;
      });
    }else{
      const n=sarjat.length, bw=lev*0.7/n;
      sarjat.forEach(function(sr,j){
        const v=sr.data[kk]||0; if(!v)return;
        const h=v/maksimi*(POHJA-20);
        parts.push('<rect x="'+(x0+lev*0.15+j*bw).toFixed(1)+'" y="'+(POHJA-h).toFixed(1)+
          '" width="'+(bw*0.92).toFixed(1)+'" height="'+h.toFixed(1)+'" fill="'+sr.vari+
          '"><title>'+esc(kk)+' · '+esc(sr.avain)+': '+eur(v)+' \u20ac</title></rect>');
      });
    }
    const lyhyt=kk.slice(2);
    parts.push('<text x="'+(x0+lev/2).toFixed(1)+'" y="'+(POHJA+16)+'" text-anchor="middle" '+
      'style="font-size:11px;fill:#6b6459">'+esc(lyhyt)+'</text>');
  });
  parts.push('</svg>');
  svgHolder.innerHTML=parts.join('');
  leg.innerHTML=sarjat.map(function(sr){
    const yht=Object.values(sr.data).reduce(function(a,b){return a+b;},0);
    const nimi=esc(sr.avain)+(tutkiOnkoOsittainen(sr.avain)?' <span class="pikkuteksti">(muut)</span>':'');
    return '<span><span class="tutki-lammas" style="background:'+sr.vari+'"></span>'+
      nimi+' <span class="pikkuteksti">'+eur(yht)+' \u20ac</span></span>';
  }).join('');
}
function tutkiToggle(avain){
  const i=TUTKI.valitut.indexOf(avain);
  if(i>=0){ TUTKI.valitut.splice(i,1); }
  else { TUTKI.valitut.push(avain); tutkiVari(avain); }
  tutkiPaivitaLamput(); tutkiPiirra();
}
// Päivitä vain valintalamppujen värit paikallaan (ei koko puun uudelleenrakennusta -> ei skrollihyppyä).
function tutkiPaivitaLamput(){
  const puu=document.getElementById('tutki-puu'); if(!puu)return;
  const rivit=puu.querySelectorAll('[data-tkat],[data-av]');
  for(let i=0;i<rivit.length;i++){
    const el=rivit[i];
    const av=el.getAttribute('data-av')||el.getAttribute('data-tkat');
    const lammas=el.querySelector('.tutki-lammas'); if(!lammas)continue;
    if(TUTKI.valitut.indexOf(av)>=0){
      lammas.style.background=tutkiVari(av); lammas.style.border='none';
    }else{
      lammas.style.background='transparent'; lammas.style.border='1px solid #c9c3b8';
    }
  }
}
function tutkiRakennaPuu(){
  const puu=document.getElementById('tutki-puu');
  if(!puu)return;
  const menot=(KAT.menot||[]).concat(KAT.tulot||[]);
  const tarkPerKat={};
  for(const kat in (DATA.kat||{})){
    const setti={};
    for(const kk in DATA.kat[kat]){
      for(const rivi of DATA.kat[kat][kk]){ if(rivi[3]) setti[rivi[3]]=1; }
    }
    tarkPerKat[kat]=Object.keys(setti).sort();
  }
  const auki=TUTKI._auki||(TUTKI._auki={});
  function lammas(av){
    return TUTKI.valitut.indexOf(av)>=0
      ? '<span class="tutki-lammas" style="background:'+tutkiVari(av)+'"></span>'
      : '<span class="tutki-lammas" style="background:transparent;border:1px solid #c9c3b8"></span>';
  }
  let h=[];
  menot.forEach(function(kat){
    if(!(DATA.kat||{})[kat])return;
    const tarkit=tarkPerKat[kat]||[];
    const nuoli=tarkit.length?(auki[kat]?'\\u25be':'\\u25b8'):'\\u00a0';
    h.push('<div class="tutki-katrivi" data-tkat="'+esc(kat)+'">'+
      '<span class="tutki-nuoli" data-toggle="'+esc(kat)+'">'+nuoli+'</span>'+
      lammas(kat)+'<span>'+esc(kat)+'</span></div>');
    tarkit.forEach(function(t){
      const av=kat+' \\u203a '+t;
      h.push('<div class="tutki-tark'+(auki[kat]?'':' piilossa')+'" data-av="'+esc(av)+'" '+
        'data-kat-ryhma="'+esc(kat)+'">'+lammas(av)+'<span>'+esc(t)+'</span></div>');
    });
  });
  puu.innerHTML=h.join('');
}
function tutkiAvaa(kat){
  TUTKI._auki=TUTKI._auki||{}; TUTKI._auki[kat]=!TUTKI._auki[kat];
  const auki=TUTKI._auki[kat];
  const puu=document.getElementById('tutki-puu'); if(!puu)return;
  const rivit=puu.querySelectorAll('[data-kat-ryhma]');
  for(let i=0;i<rivit.length;i++){
    if(rivit[i].getAttribute('data-kat-ryhma')!==kat)continue;
    if(auki)rivit[i].classList.remove('piilossa'); else rivit[i].classList.add('piilossa');
  }
  const nuolet=puu.querySelectorAll('.tutki-nuoli');
  for(let i=0;i<nuolet.length;i++){
    if(nuolet[i].getAttribute('data-toggle')===kat){ nuolet[i].textContent=auki?'\\u25be':'\\u25b8'; }
  }
}
let SERVER=false;
const MUUT={rivit:{},saannot:[],poistot:[]};
const PSP=['klarna','paytrail','trustly','zettle','sumup','vfi*','ptl*','mob.pay','vipps','mobilepay','epassi','nyx*','adyen','stripe'];
function eur(x){return x.toLocaleString('fi-FI',{minimumFractionDigits:2,maximumFractionDigits:2});}
function esc(s){const d=document.createElement('div');d.textContent=s==null?'':s;return d.innerHTML;}
function sulje(){
  document.getElementById('paneeli').style.display='none';
  if(PANEELI&&PANEELI.haku){
    const k=document.getElementById('haku');
    if(k){k.value='';}
  }
  PANEELI=null;
}
let MUOKKAUS=null;
let PANEELI=null;
let VALINTA=[];
let ANKKURI=null;
function soveltaKasin(id,kat,tark){
  const s=etsiTuple(id);
  if(s){
    s.t[3]=tark;s.t[6]='k\u00e4sin';
    if(s.kat!==kat){
      DATA.kat[s.kat][s.kk].splice(s.i,1);
      if(!DATA.kat[kat]){DATA.kat[kat]={};}
      if(!DATA.kat[kat][s.kk]){DATA.kat[kat][s.kk]=[];}
      DATA.kat[kat][s.kk].unshift(s.t);
    }
  }
  const tr=document.getElementById('rivi-'+id);
  if(tr){
    tr.classList.add('tallennettu');
    const pm=tr.querySelector('.perus');
    if(pm){pm.textContent='\u270e';pm.title='k\u00e4sin';}
    const sel=tr.querySelector('.katsel'); if(sel){sel.value=kat;}
    const ip=tr.querySelector('.tarkinp'); if(ip){ip.value=tark;}
  }
}
function paivitaSivu(kohde,viesti){
  if(viesti){try{sessionStorage.setItem('rahaputki_viesti',viesti);}catch(err){}}
  if(kohde==='saannot'){location.hash='saannot';}
  else if(kohde==='yhteistalous'){location.hash='yhteistalous';}
  else if(PANEELI&&PANEELI.haku){location.hash='haku='+encodeURIComponent(PANEELI.haku);}
  else if(PANEELI&&PANEELI.kk_laji){location.hash='kklaji='+PANEELI.kk_laji+'&kkm='+PANEELI.kk_kk;}
  else if(PANEELI&&PANEELI.kat){location.hash='kat='+encodeURIComponent(PANEELI.kat)+(PANEELI.kk?'&kk='+PANEELI.kk:'')+(PANEELI.tark?'&tark='+encodeURIComponent(PANEELI.tark):'');}
  location.reload();
}
function riviLista(){
  return Array.prototype.slice.call(document.querySelectorAll('#paneeli tr')).filter(function(x){
    return x.id&&x.id.indexOf('rivi-')===0;});
}
function paivitaValinta(){
  riviLista().forEach(function(tr){
    tr.classList.toggle('valittu',VALINTA.indexOf(tr.id.slice(5))>=0);});
  const p=document.getElementById('massapalkki');
  if(p){
    const ns=document.getElementById('massa-n');
    if(ns){ns.textContent=VALINTA.length;}
    p.style.display=VALINTA.length>1?'flex':'none';
  }
}
function massaMuuta(){
  const sel=document.querySelector('.katsel[data-id="__massa__"]');
  const kat=sel?sel.value:'';
  const tark=(document.getElementById('massa-tark')||{value:''}).value.trim().toLowerCase();
  if(!kat||kat==='__uusi__'){alert('valitse kategoria');return;}
  const idt=VALINTA.slice();
  if(!idt.length){return;}
  const kuvat=idt.map(tilannekuva).filter(function(x){return x;});
  if(SERVER){
    fetch('api/muutos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({idt:idt,kategoria:kat,tarkenne:tark})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        idt.forEach(function(id){soveltaKasin(id,kat,tark);});
        VALINTA=[];ANKKURI=null;paivitaValinta();
        KUMOA=kuvat;
        naytaKumoa(v.paivitetty+' rivi\u00e4 muutettu k\u00e4sin \u2713');
      });
  }else{
    idt.forEach(function(id){
      MUUT.rivit[id]={kategoria:kat,tarkenne:tark};
      soveltaKasin(id,kat,tark);
    });
    KUMOA=kuvat;
    VALINTA=[];ANKKURI=null;paivitaValinta();paivitaPalkki();
    naytaKumoa(idt.length+' rivi\u00e4 jonossa');
  }
}
function saannonTiedot(el){
  // Säännön tiedot ovat rivillä kerran, eivät jokaisessa linkissä.
  const tr=el.closest('tr');
  return {malli:tr.getAttribute('data-malli'),kategoria:tr.getAttribute('data-kategoria'),
          ehto:tr.getAttribute('data-ehto')};
}
function muokkaaRivi(tr, a){
  if(MUOKKAUS){MUOKKAUS.tr.innerHTML=MUOKKAUS.html;}
  MUOKKAUS={tr:tr,html:tr.innerHTML,vanha:saannonTiedot(a)};
  const osat=MUOKKAUS.vanha.kategoria.split(':');
  tr.innerHTML='<td class="num"></td>'+
    '<td><input id="mk-malli" class="minp" size="20" value="'+esc(MUOKKAUS.vanha.malli)+'"></td>'+
    '<td>'+katvalikko('__muok__',osat[0])+' <input id="mk-tark" class="tarkinp" data-id="__muok2__" '+
    'list="tarklist" placeholder="tarkenne" value="'+esc(osat.slice(1).join(':'))+'"></td>'+
    '<td><input id="mk-ehto" class="minp" size="8" value="'+esc(MUOKKAUS.vanha.ehto)+'"></td>'+
    '<td class="num"><span id="mk-osuma" class="pikkuteksti"></span></td>'+
    '<td><a href="#" id="mk-tallenna"><b>tallenna</b></a> \u00b7 <a href="#" id="mk-peru">peru</a></td>';
  osumalaskuri(MUOKKAUS.vanha.malli,'mk-osuma');
}
let OSUMA_AJASTIN=null;
function osumalaskuri(teksti, kohde, viive){
  if(OSUMA_AJASTIN){clearTimeout(OSUMA_AJASTIN);}
  const heti=document.getElementById(kohde);
  if(heti&&teksti.trim()){heti.textContent='lasketaan\u2026';}
  OSUMA_AJASTIN=setTimeout(function(){
    const el=document.getElementById(kohde);
    if(!el){return;}
    const malli=teksti.trim().toLowerCase();
    if(!malli){el.textContent='';return;}
    if(SERVER){
      fetch('api/saanto-osuma',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({malli:malli})})
        .then(function(r){return r.json();}).then(function(v){
          if(v.ok){el.textContent='osuu '+v.osuu+' riviin';
            el.title=(v.esimerkit||[]).join(' | ');}
          else{el.textContent=v.virhe||'';}
        });
    }else{
      let n=0, re2=null;
      const os=malli.indexOf('re:')===0?null:malli;
      if(!os){try{re2=new RegExp(malli.slice(3),'i');}catch(err){el.textContent='regex-virhe';return;}}
      for(const k in DATA.kat){const kuut=DATA.kat[k];
        for(const m in kuut){kuut[m].forEach(function(t){
          const tx=(String(t[2])+' '+String(t[7]||'')).toLowerCase();
          if(os?tx.indexOf(os)>=0:re2.test(tx)){n++;}
        });}}
      el.textContent='~'+n+' rivi\u00e4 (porattavista)';
    }
  },viive===0?0:2000);
}
function kysyPakota(v){
  if(!v.kasin_voisi){return false;}
  let m='Uusi s\u00e4\u00e4nt\u00f6 osuisi ensimm\u00e4isen\u00e4 my\u00f6s '+v.kasin_voisi+
    ' k\u00e4sin/oletus-luokiteltuun riviin';
  if(v.kasin_esim&&v.kasin_esim.length){m+=' (esim. '+v.kasin_esim.join(' | ')+')';}
  return confirm(m+'.'+String.fromCharCode(10)+
    'OK = my\u00f6s ne siirtyv\u00e4t noudattamaan s\u00e4\u00e4nt\u00f6\u00e4. '+
    'Peruuta = ne pysyv\u00e4t k\u00e4sivalinnoissaan.');
}
function toteutaSaanto(malli,kat,tark,ehto,poistaen,valmisTeksti,pakota,kohde){
  fetch('api/saanto',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({malli:malli,kategoria:kat,tarkenne:tark,ehto:ehto,poistaen:poistaen,
      pakota:!!pakota})})
    .then(function(r){return r.json();}).then(function(w){
      if(w.ok){
        let vt=valmisTeksti+' \u2014 '+w.muuttui+' rivi\u00e4 luokiteltu uudelleen';
        if(!w.muuttui){vt+=' \u26a0 jos odotit muutoksia, aikaisempi s\u00e4\u00e4nt\u00f6 '+
          'todenn\u00e4k\u00f6isesti varjostaa uutta \u2014 katso S\u00e4\u00e4nn\u00f6t-taulukon Osuu/Perusteena-sarakkeet';}
        paivitaSivu(kohde||'paneeli',vt);
      }
      else{alert(w.virhe||'virhe');}
    });
}
function perusSymboli(p){
  if(!p)return '\u00b7';
  if(p.indexOf('s\u00e4\u00e4nt\u00f6')===0)return '\u00a7';
  if(p==='k\u00e4sin')return '\u270e';
  if(p==='oletus')return '\u25e6';
  if(p==='oma tili')return '\u21c4';
  return '\u00b7';
}
function perus(p){
  if(!p)return '';
  let t=p, lisa='';
  if(p.indexOf('s\u00e4\u00e4nt\u00f6: ')===0){
    const eh=SAANTOEHDOT[p.slice(8)];
    if(eh){t=p+' \u00b7 '+eh;}
    if(SAANTOTIEDOT[p.slice(8)]){
      const st=SAANTOTIEDOT[p.slice(8)];
      t=p+' \u2192 '+st.kategoria+(st.ehto?' ('+st.ehto+')':'')+
        String.fromCharCode(10)+'klikkaa: muokkaa t\u00e4t\u00e4 s\u00e4\u00e4nt\u00f6\u00e4';
      lisa=' saantoperus';
    }
  }
  return '<span class="perus'+lisa+'" title="'+esc(t)+'">'+perusSymboli(p)+'</span> ';
}
function muokkaaSaantoaLomakkeella(mallinorm){
  const st=SAANTOTIEDOT[mallinorm];
  const f=document.getElementById('sf-malli');
  if(!st||!f){return false;}
  const osat=String(st.kategoria).split(':');
  f.value=st.malli;
  const sel=document.querySelector('.katsel[data-id="__saanto__"]');
  if(sel){
    if(!Array.prototype.some.call(sel.options,function(o){return o.value===osat[0];})){
      const o=document.createElement('option');o.value=osat[0];o.textContent=osat[0];sel.appendChild(o);
    }
    sel.value=osat[0];
  }
  const tark=document.getElementById('sf-tark');
  if(tark){tark.value=osat.slice(1).join(':');}
  const eh=document.getElementById('sf-ehto');
  if(eh){eh.value=st.ehto||'';}
  SF_KORVAA={malli:st.malli,kategoria:st.kategoria,ehto:st.ehto||''};
  paivitaLomakkeenTila();
  f.scrollIntoView({block:'center'});
  f.focus();
  osumalaskuri(f.value,'sf-osuma',0);
  return true;
}
function paivitaLomakkeenTila(){
  const otsikko=document.getElementById('sf-otsikko');
  const nappi=document.getElementById('sf-nappi');
  const peru=document.getElementById('sf-peru');
  if(!otsikko||!nappi){return;}
  if(SF_KORVAA){
    otsikko.textContent='Muokataan s\u00e4\u00e4nt\u00f6\u00e4 '+SF_KORVAA.malli+
      ' \u2192 '+SF_KORVAA.kategoria+':';
    nappi.textContent='Tallenna muutos';
    if(peru){peru.style.display='';}
  }else{
    otsikko.textContent='Uusi s\u00e4\u00e4nt\u00f6:';
    nappi.textContent='Lis\u00e4\u00e4 s\u00e4\u00e4nt\u00f6';
    if(peru){peru.style.display='none';}
  }
}
function peruSaantomuokkaus(){
  SF_KORVAA=null;
  const f=document.getElementById('sf-malli');
  if(f){f.value='';}
  const tark=document.getElementById('sf-tark');
  if(tark){tark.value='';}
  const eh=document.getElementById('sf-ehto');
  if(eh){eh.value='';}
  const os=document.getElementById('sf-osuma');
  if(os){os.textContent='';}
  paivitaLomakkeenTila();
}
let KUMOA=null;
function tilannekuva(id){
  const s=etsiTuple(id);
  if(!s)return null;
  return {id:id,kategoria:s.kat,tarkenne:s.t[3],peruste:s.t[6]};
}
function soveltaPalautus(rp){
  const s=etsiTuple(rp.id);
  if(s){
    s.t[3]=rp.tarkenne;s.t[6]=rp.peruste;
    if(s.kat!==rp.kategoria){
      DATA.kat[s.kat][s.kk].splice(s.i,1);
      if(!DATA.kat[rp.kategoria]){DATA.kat[rp.kategoria]={};}
      if(!DATA.kat[rp.kategoria][s.kk]){DATA.kat[rp.kategoria][s.kk]=[];}
      DATA.kat[rp.kategoria][s.kk].unshift(s.t);
    }
  }
  const tr=document.getElementById('rivi-'+rp.id);
  if(tr){
    const pm=tr.querySelector('.perus');
    if(pm){pm.textContent=perusSymboli(rp.peruste);pm.title=rp.peruste||'';}
    const sel=tr.querySelector('.katsel'); if(sel){sel.value=rp.kategoria;}
    const ip=tr.querySelector('.tarkinp'); if(ip){ip.value=rp.tarkenne;}
    tr.classList.remove('tallennettu');
  }
}
document.addEventListener('click',function(ev){
  const b=ev.target.closest('.epnappi');
  if(!b)return;
  b.closest('li').querySelectorAll('button').forEach(function(x){x.disabled=true;});
  const vapaa=function(){b.closest('li').querySelectorAll('button').forEach(
    function(x){x.disabled=false;});};
  fetch('api/epailty',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({tunnus:b.getAttribute('data-tunnus'),
                         lisaa:!!b.getAttribute('data-lisaa')})})
    .then(function(r){return r.json();}).then(function(v){
      if(!v.ok){vapaa();alert(v.virhe||'virhe');return;}
      location.reload();
    }).catch(function(err){vapaa();alert('ei onnistunut: '+err);});
});
// Yhteiskulun lomake. Käyttäjä valitsee lajin sanoin ja kirjoittaa summan ilman
// etumerkkiä; miinus on ohjelman sisäinen tapa merkitä hyvitys.
function olLomake(){
  const laji=document.querySelector('input[name="ol-laji"]:checked').value;
  let t=document.getElementById('ol-summa').value.replace(/[\\s\u00a0\u20ac]/g,'')
    .replace('\u2212','-');
  if(t.indexOf(',')>=0){t=t.replace(/\\./g,'').replace(',','.');}
  const luku=/^-?\\d+(\\.\\d+)?$/.test(t)?Math.round(Math.abs(parseFloat(t))*100)/100:0;
  const u={laji:laji,summa:laji==='hyvitys'?-luku:luku,
    kuvaus:document.getElementById('ol-kuvaus').value.trim(),
    pvm:document.getElementById('ol-pvm').value,
    maksaja:document.getElementById('ol-maksaja').value,
    jakajat:Array.prototype.slice.call(document.querySelectorAll('.ol-osall'))
      .filter(function(x){return x.checked;}).map(function(x){return x.value;}),virhe:''};
  if(!u.kuvaus){u.virhe='Kirjoita, mist\u00e4 kulusta on kyse. Teksti n\u00e4kyy laskulla.';}
  else if(!luku){u.virhe='Anna summa numeroina, esim. 45,50.';}
  else if(!u.pvm){u.virhe='Valitse p\u00e4iv\u00e4.';}
  else if(!u.jakajat.length){u.virhe='Valitse v\u00e4hint\u00e4\u00e4n yksi, jonka kesken summa jaetaan.';}
  return u;
}
function olLoppu(pvm){
  if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
  fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({laskun_loppu:pvm})})
    .then(function(r){return r.json();}).then(function(v){
      if(!v.ok){alert(v.virhe||'virhe');return;}
      paivitaSivu('yhteistalous','kauden loppu vaihdettu \u2713');});
}
function olEsikatselu(nayta){
  const p=document.getElementById('ol-esikatselu');
  if(!p)return;
  const t=olLomake(), hyv=t.laji==='hyvitys';
  document.getElementById('ol-maksajaotsikko').textContent=hyv?'Kuka sai rahat?':'Kuka maksoi?';
  p.className='ol-esikatselu'+(nayta&&t.virhe?' ol-varoitus':'');
  if(nayta&&t.virhe){p.textContent=t.virhe;return;}
  if(!t.summa||!t.jakajat.length){p.textContent='';return;}
  const e2=function(x){return x.toFixed(2).replace('.',',')+' \u20ac';};
  const s=Math.abs(t.summa), kukin=s/t.jakajat.length;
  const oma=t.jakajat.indexOf(t.maksaja)>=0?kukin:0;
  let m=t.jakajat.join(', ')+': '+(hyv?'hyvityst\u00e4 ':'osuus ')+e2(kukin)+
    (t.jakajat.length>1?' kukin':'')+'. ';
  if(s-oma>0.004){m+=t.maksaja+(hyv?' on velkaa muille ':' saa muilta ')+e2(s-oma)+'.';}
  else{m+='T\u00e4m\u00e4 ei muuta kenenk\u00e4\u00e4n saldoa.';}
  const alku=document.getElementById('ol-lomake').getAttribute('data-alku');
  const loppu=document.getElementById('ol-lomake').getAttribute('data-loppu');
  if(t.pvm&&t.pvm>loppu){m+=' Huom: p\u00e4iv\u00e4 on kauden j\u00e4lkeen, joten t\u00e4m\u00e4 tulee seuraavalle laskulle.';}
  if(t.pvm&&t.pvm<alku){m+=' Huom: p\u00e4iv\u00e4 on ennen t\u00e4m\u00e4n kauden alkua.';}
  p.textContent=m;
}
['input','change'].forEach(function(l){document.addEventListener(l,function(ev){
  if(ev.target.closest&&ev.target.closest('#ol-lomake')){
    // Käsin kirjoitettu miinus tarkoittaa hyvitystä.
    if(ev.target.id==='ol-summa'&&/^\\s*[-\u2212]/.test(ev.target.value)){
      document.querySelector('input[name="ol-laji"][value="hyvitys"]').checked=true;}
    olEsikatselu();}
});});
function vapautaRivi(vid){
  fetch('api/vapauta',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({id:vid})})
    .then(function(r){return r.json();}).then(function(v){
      if(!v.ok){alert(v.virhe||'virhe');return;}
      soveltaPalautus({id:vid,kategoria:v.kategoria,tarkenne:v.tarkenne,peruste:v.peruste});
      merkitse(null,'vapautettu \u2713 \u2014 rivi luokittui: '+v.kategoria+
        (v.tarkenne?':'+v.tarkenne:'')+' ('+(v.peruste||'avoin')+')');
    });
}
function naytaKumoa(teksti){
  const t=document.getElementById('tila');
  if(!t)return;
  t.innerHTML=esc(teksti)+' \u00b7 <a href="#" id="kumoa-linkki">kumoa</a>';
}
function katvalikko(id,valittu){
  let h='<select class="katsel" data-id="'+id+'">';
  const ryhmat=[['Menot',KAT.menot],['Tulot',KAT.tulot],['Siirrot ym.',KAT.pois]];
  ryhmat.forEach(function(g){
    h+='<optgroup label="'+g[0]+'">';
    g[1].forEach(function(k){h+='<option'+(k===valittu?' selected':'')+'>'+esc(k)+'</option>';});
    h+='</optgroup>';
  });
  h+='<option value="__uusi__">+ uusi kategoria\u2026</option></select>';
  return h;
}
function etsiTuple(id){
  for(const k in DATA.kat){const kuut=DATA.kat[k];
    for(const m in kuut){const l=kuut[m];
      for(let i=0;i<l.length;i++){if(l[i][5]===id){return {kat:k,kk:m,i:i,t:l[i]};}}}}
  return null;
}
const KKNIMET=['tammikuu','helmikuu','maaliskuu','huhtikuu','toukokuu','kes\u00e4kuu',
  'hein\u00e4kuu','elokuu','syyskuu','lokakuu','marraskuu','joulukuu'];
function kkOtsikko(m){return KKNIMET[parseInt(m.slice(5,7),10)-1]+' '+m.slice(0,4);}
function riviHtml(t,katR){
  const selite=(t[7]&&t[7]!==t[2])?'<div class="selite2'+(katR==='TARKISTA'?' tarkselite':'')+
    '">'+esc(t[7])+'</div>':'';
  const etu=t[1]<0?(KAT.tulot.indexOf(katR)>=0?' miinus':' plus'):'';
  const var_=t[8]==='varaus'?'<span class="varausmerkki" title="Pankki ei ole viel\u00e4 '+
    'kirjannut t\u00e4t\u00e4 \u2014 summa tai p\u00e4iv\u00e4 voi viel\u00e4 muuttua, '+
    'ja veloitus voi my\u00f6s raueta">varaus</span> ':'';
  return '<tr id="rivi-'+t[5]+'" class="'+(t[8]==='varaus'?'varausrivi':'')+
    '"><td class="pvm2" title="'+t[0]+'">'+
    parseInt(t[0].slice(8),10)+'.'+parseInt(t[0].slice(5,7),10)+'.</td><td>'+var_+perus(t[6])+esc(t[2])+
    ' <a href="#" class="saantolinkki" data-saaja="'+esc(t[2])+'">s\u00e4\u00e4nt\u00f6</a>'+selite+'</td>'+
    '<td>'+katvalikko(t[5],katR)+' <input class="tarkinp" list="tarklist" data-id="'+t[5]+
    '" value="'+esc(t[3])+'" placeholder="tarkenne"></td>'+
    '<td class="tili2">'+esc(t[4])+'</td><td class="num'+etu+'">'+eur(t[1])+'</td></tr>';
}
function lomakeJaMassa(katX){
  return '<div class="sform"><b id="sf-otsikko">Uusi s\u00e4\u00e4nt\u00f6:</b>'+
    '<input id="sf-malli" placeholder="osamerkkijono, esim. brang" size="22">'+
    '<span>\u2192</span>'+katvalikko('__saanto__',katX)+
    '<input id="sf-tark" class="tarkinp" list="tarklist" placeholder="tarkenne">'+
    '<input id="sf-ehto" placeholder="ehto: min=50 / max=50" size="12" title="summaraja itseisarvosta; tyhj\u00e4 = ei rajaa">'+
    '<span id="sf-osuma" class="pikkuteksti"></span>'+
    '<button id="sf-nappi">Lis\u00e4\u00e4 s\u00e4\u00e4nt\u00f6</button>'+
    '<a href="#" id="sf-peru" style="display:none">peru muokkaus</a>'+
    '<span class="pikkuteksti">osuu saajaan/selitteeseen, luokittelee my\u00f6s avoimet rivit</span></div>'+
    '<div id="massapalkki"><b><span id="massa-n"></span> rivi\u00e4 valittu:</b>'+
    katvalikko('__massa__','TARKISTA')+
    '<input id="massa-tark" class="tarkinp" data-id="__massa9__" list="tarklist" placeholder="tarkenne">'+
    '<button id="massa-nappi">Muuta valitut</button>'+
    '<a href="#" id="massa-tyhjenna">tyhjenn\u00e4</a>'+
    '<span class="pikkuteksti">\u2318/Ctrl = lis\u00e4\u00e4, Shift = v\u00e4li</span></div>';
}
function avaa(kat, kk, tark){
  SF_KORVAA=null;
  const p=document.getElementById('paneeli');
  const kdata0=DATA.kat[kat]||{};
  let kdata=kdata0;
  if(tark){
    kdata={};
    Object.keys(kdata0).forEach(function(m){
      const ts=kdata0[m].filter(function(t){
        return ((t[3]||'').trim()||'(ei tarkennetta)')===tark;});
      if(ts.length){kdata[m]=ts;}});
  }
  const kaikki=DATA.kk;
  const summat=kaikki.map(function(m){return (kdata[m]||[]).reduce(function(a,t){return a+t[1];},0);});
  const max=Math.max.apply(null, summat.map(Math.abs).concat([1]));
  const W=880,H=160,POHJA=126,lev=W/kaikki.length;
  let svg='<svg viewBox="0 0 '+W+' '+H+'"><line x1="0" y1="'+POHJA+'" x2="'+W+'" y2="'+POHJA+'" stroke="#8a857c"/>';
  kaikki.forEach(function(m,i){
    const h=Math.abs(summat[i])/max*(POHJA-12);
    const y=summat[i]>=0?POHJA-h:POHJA;
    const vari=(m===kk)?'#26241f':'#b3502d';
    svg+='<rect data-kat="'+esc(kat)+'"'+(tark?' data-tark="'+esc(tark)+'"':'')+' data-kk="'+m+'" x="'+(i*lev+lev*0.18).toFixed(1)+'" y="'+y.toFixed(1)+
      '" width="'+(lev*0.64).toFixed(1)+'" height="'+h.toFixed(1)+'" fill="'+vari+'" style="cursor:pointer">'+
      '<title>'+m+': '+eur(summat[i])+' \u20ac</title></rect>';
    if(kaikki.length<=16||i%2===0){svg+='<text x="'+(i*lev+lev/2).toFixed(1)+'" y="'+(POHJA+15)+
      '" text-anchor="middle" class="aks">'+m.slice(5)+'/'+m.slice(2,4)+'</text>';}
  });
  const MA=summat.map(function(v,i){return i<2?null:(summat[i]+summat[i-1]+summat[i-2])/3;});
  let pts='';
  MA.forEach(function(v,i){if(v===null)return;
    pts+=(i*lev+lev/2).toFixed(1)+','+(POHJA-Math.max(v,0)/max*(POHJA-12)).toFixed(1)+' ';});
  if(pts){svg+='<polyline points="'+pts+'" fill="none" stroke="#26241f" stroke-width="2"/>';}
  svg+='</svg>';
  svg+='<p class="pikkuteksti" style="margin:.2rem 0 0">tumma viiva = 3 kk liukuva keskiarvo '+
    '\u00b7 luokitteluperuste: \u00a7 s\u00e4\u00e4nt\u00f6 \u2014 klikkaa rivin merkki\u00e4 n\u00e4hd\u00e4ksesi mik\u00e4 s\u00e4\u00e4nt\u00f6 '+
    '\u270e k\u00e4sin \u25e6 oletus \u21c4 oma tili \u00b7 klikkaa rivi\u00e4 valitaksesi '+
    '(\u2318/Ctrl lis\u00e4\u00e4, Shift ottaa v\u00e4lin)</p>';
  const lomake=lomakeJaMassa(kat);
  let tarkTaulu='';
  (function(){
    if(tark){tarkTaulu='<p class="pikkuteksti"><a href="#" class="klik" data-kat="'+esc(kat)+
      '">\u2190 kaikki tarkenteet</a></p>';return;}
    const perT={},jarj=[];
    kaikki.forEach(function(m){(kdata0[m]||[]).forEach(function(t){
      const tk=(t[3]||'').trim()||'(ei tarkennetta)';
      if(!perT[tk]){perT[tk]={yht:0};jarj.push(tk);}
      perT[tk][m]=(perT[tk][m]||0)+t[1];perT[tk].yht+=t[1];});});
    const aidot=jarj.filter(function(x){return x!=='(ei tarkennetta)';});
    if(!aidot.length){return;}
    jarj.sort(function(a,b){return Math.abs(perT[b].yht)-Math.abs(perT[a].yht);});
    let h='<details'+(aidot.length<=8?' open':'')+'><summary>Tarkenteet kuukausittain ('+aidot.length+')</summary>'+
      '<table><tr><th>tarkenne</th>';
    kaikki.forEach(function(m){h+='<th class="num">'+m.slice(5)+'/'+m.slice(2,4)+'</th>';});
    h+='<th class="num">yht</th></tr>';
    jarj.forEach(function(tk){
      h+='<tr><td><a href="#" class="klik" data-kat="'+esc(kat)+'" data-tark="'+esc(tk)+'">'+esc(tk)+'</a></td>';
      kaikki.forEach(function(m){const v=perT[tk][m];
        h+='<td class="num">'+(v?'<a href="#" class="klik" data-kat="'+esc(kat)+'" data-kk="'+m+
          '" data-tark="'+esc(tk)+'">'+eur(v)+'</a>':'')+'</td>';});
      h+='<td class="num"><b>'+eur(perT[tk].yht)+'</b></td></tr>';});
    h+='</table></details>';
    tarkTaulu=h;
  })();

  const kuut=kk?[kk]:kaikki.slice().reverse();
  let rivit='';
  kuut.forEach(function(m){
    const ts=kdata[m]||[]; if(!ts.length)return;
    const sum=ts.reduce(function(a,t){return a+t[1];},0);
    rivit+='<tr class="kkots"><td colspan="4">'+kkOtsikko(m)+'</td><td class="num">'+eur(sum)+'</td></tr>';
    ts.forEach(function(t){rivit+=riviHtml(t,kat);});
  });
  p.innerHTML='<div class="pkortti"><div class="privi"><h2 style="margin:0">'+esc(kat)+(tark?' \u00b7 '+esc(tark):'')+(kk?' \u00b7 '+kk:'')+
    '</h2><span class="pikkuteksti">'+(kk?'<a href="#" data-kat="'+esc(kat)+'"'+(tark?' data-tark="'+esc(tark)+'"':'')+'>kaikki kuukaudet</a> \u00b7 ':'')+
    '<a href="#" class="katpoisto" data-kat="'+esc(kat)+'">poista kategoria\u2026</a> \u00b7 '+
    '<a href="#" id="psulje">sulje \u2715</a></span></div>'+svg+tarkTaulu+lomake+
    '<table><tr><th>Pvm</th><th>Saaja</th><th>Kategoria \u00b7 tarkenne</th><th>Tili</th><th>\u20ac</th></tr>'+
    (rivit||'<tr><td colspan="5">ei tapahtumia</td></tr>')+'</table></div>';
  p.style.display='block';
  PANEELI={kat:kat,kk:kk||'',tark:tark||''};
  VALINTA=[];ANKKURI=null;
  p.scrollIntoView({behavior:'smooth',block:'nearest'});
}
function haku(termi){
  const t0=termi.trim().toLowerCase();
  if(t0.length<2){
    if(t0.length===1){merkitse(null,'kirjoita v\u00e4hint\u00e4\u00e4n 2 merkki\u00e4');}
    if(PANEELI&&PANEELI.haku){sulje();}
    return;
  }
  const p=document.getElementById('paneeli');
  const kuut={};
  let n=0,summa=0;
  for(const k in DATA.kat){const kk=DATA.kat[k];
    for(const m in kk){kk[m].forEach(function(t){
      const teksti=(String(t[2])+' '+String(t[3])+' '+String(t[4])+' '+String(t[7]||'')+' '+k+
        ' '+String(t[1])+' '+String(t[1]).replace('.',',')).toLowerCase();
      if(teksti.indexOf(t0)>=0){
        if(!kuut[m]){kuut[m]=[];}
        kuut[m].push([t,k]);n++;summa+=t[1];
      }});}}
  const kkLista=Object.keys(kuut).sort().reverse();
  let rivit='',naytetty=0;
  kkLista.forEach(function(m){
    if(naytetty>=400){return;}
    const ts=kuut[m];
    ts.sort(function(a,b){return a[0][0]<b[0][0]?1:-1;});
    const sum=ts.reduce(function(a,x){return a+x[0][1];},0);
    rivit+='<tr class="kkots"><td colspan="4">'+kkOtsikko(m)+'</td><td class="num">'+eur(sum)+'</td></tr>';
    ts.forEach(function(x){if(naytetty<400){rivit+=riviHtml(x[0],x[1]);naytetty++;}});
  });
  p.innerHTML='<div class="pkortti"><div class="privi"><h2 style="margin:0">Haku: \u201d'+esc(t0)+
    '\u201d</h2><span class="pikkuteksti"><a href="#" id="psulje">sulje \u2715</a></span></div>'+
    '<p class="pikkuteksti">'+n+' rivi\u00e4 \u00b7 nettosumma '+eur(summa)+' \u20ac'+
    (n>400?' \u00b7 n\u00e4ytet\u00e4\u00e4n 400 ensimm\u00e4ist\u00e4':'')+
    ' \u00b7 valinta ja massamuutos toimivat my\u00f6s t\u00e4\u00e4ll\u00e4</p>'+
    lomakeJaMassa('TARKISTA')+
    '<table><tr><th>Pvm</th><th>Saaja</th><th>Kategoria \u00b7 tarkenne</th><th>Tili</th><th>\u20ac</th></tr>'+
    (rivit||'<tr><td colspan="5">ei osumia</td></tr>')+'</table></div>';
  p.style.display='block';
  PANEELI={haku:t0};
  VALINTA=[];ANKKURI=null;
}
function kuukausi(kk, laji){
  const p=document.getElementById('paneeli');
  const katLista=(laji==='menot')?KAT.menot.concat(['TARKISTA']):KAT.tulot;
  const ryhmat=[];
  let n=0,summa=0;
  katLista.forEach(function(k){
    const ts=(DATA.kat[k]&&DATA.kat[k][kk])?DATA.kat[k][kk].slice():[];
    if(!ts.length){return;}
    ts.sort(function(a,b){return a[0]<b[0]?1:-1;});
    const sum=ts.reduce(function(a,t){return a+t[1];},0);
    ryhmat.push([k,sum,ts]);
    n+=ts.length;summa+=sum;
  });
  ryhmat.sort(function(a,b){return b[1]-a[1];});
  let rivit='';
  ryhmat.forEach(function(g){
    rivit+='<tr class="kkots"><td colspan="4" class="klik" data-kat="'+esc(g[0])+
      '" data-kk="'+kk+'">'+esc(g[0])+'</td><td class="num">'+eur(g[1])+'</td></tr>';
    g[2].forEach(function(t){rivit+=riviHtml(t,g[0]);});
  });
  p.innerHTML='<div class="pkortti"><div class="privi"><h2 style="margin:0">'+
    (laji==='menot'?'Menot \u00b7 ':'Tulot \u00b7 ')+kkOtsikko(kk)+'</h2><span class="pikkuteksti">'+
    '<a href="#" id="psulje">sulje \u2715</a></span></div>'+
    '<p class="pikkuteksti">'+n+' rivi\u00e4 \u00b7 yhteens\u00e4 '+eur(summa)+
    ' \u20ac \u00b7 kategoriat suurimmasta pienimp\u00e4\u00e4n \u00b7 klikkaa rivi\u00e4 valitaksesi</p>'+
    lomakeJaMassa('TARKISTA')+
    '<table><tr><th>Pvm</th><th>Saaja</th><th>Kategoria \u00b7 tarkenne</th><th>Tili</th><th>\u20ac</th></tr>'+
    (rivit||'<tr><td colspan="5">ei tapahtumia</td></tr>')+'</table></div>';
  p.style.display='block';
  PANEELI={kk_laji:laji,kk_kk:kk};
  VALINTA=[];ANKKURI=null;
  p.scrollIntoView({behavior:'smooth',block:'nearest'});
}
function haeRivi(id){
  const sel=document.querySelector('.katsel[data-id="'+id+'"]');
  const inp=document.querySelector('.tarkinp[data-id="'+id+'"]');
  return {kategoria:sel?sel.value:'',tarkenne:inp?inp.value.trim().toLowerCase():''};
}
function merkitse(id,teksti){
  const tr=document.getElementById('rivi-'+id);
  if(tr){tr.classList.add('tallennettu');}
  const t=document.getElementById('tila');
  if(t&&teksti){t.textContent=teksti;}
}
function paivitaPalkki(){
  const n=Object.keys(MUUT.rivit).length+MUUT.saannot.length+MUUT.poistot.length;
  const palkki=document.getElementById('muutospalkki');
  document.getElementById('muutosteksti').textContent=n+' tallentamatonta muutosta';
  palkki.style.display=n?'block':'none';
}
function tallennaRivi(id){
  const m=haeRivi(id);
  if(m.kategoria==='__uusi__'){
    const nimi=prompt('Uuden kategorian nimi:');
    if(!nimi){avaa(document.querySelector('#paneeli h2').textContent);return;}
    if(SERVER){
      fetch('api/kategoria',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({nimi:nimi})}).then(function(r){return r.json();}).then(function(v){
          if(!v.ok){alert(v.virhe||'virhe');return;}
          KAT.menot.push(nimi);
          KAT.menot.sort(function(a,b){return a.toLowerCase()<b.toLowerCase()?-1:1;});
          const sel=document.querySelector('.katsel[data-id="'+id+'"]');
          const o=document.createElement('option');o.textContent=nimi;
          sel.querySelector('optgroup').appendChild(o);sel.value=nimi;
          tallennaRivi(id);
        });
    }else{alert('Uusi kategoria lis\u00e4t\u00e4\u00e4n config.json:iin (tai k\u00e4yt\u00e4 selaa-tilaa).');}
    return;
  }
  const kuva=tilannekuva(id);
  if(SERVER){
    fetch('api/muutos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id:id,kategoria:m.kategoria,tarkenne:m.tarkenne})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'tallennus ep\u00e4onnistui');return;}
        soveltaKasin(id,m.kategoria,m.tarkenne);
        if(kuva){KUMOA=[kuva];}
        naytaKumoa('tallennettu k\u00e4sin \u2713 (s\u00e4\u00e4nn\u00f6t eiv\u00e4t koske t\u00e4h\u00e4n en\u00e4\u00e4)');
      }).catch(function(){alert('yhteys palvelimeen katkesi \u2014 k\u00e4ynnist\u00e4 selaa uudelleen');});
  }else{
    MUUT.rivit[id]=m;
    soveltaKasin(id,m.kategoria,m.tarkenne);
    if(kuva){KUMOA=[kuva];}
    paivitaPalkki();
  }
}
function lisaaSaanto(){
  const korvaa=SF_KORVAA?[{malli:SF_KORVAA.malli,kategoria:SF_KORVAA.kategoria,
                           ehto:SF_KORVAA.ehto}]:null;
  const malli=document.getElementById('sf-malli').value.trim().toLowerCase();
  const kat=document.querySelector('.katsel[data-id="__saanto__"]').value;
  const tark=document.getElementById('sf-tark').value.trim().toLowerCase();
  const ehto=document.getElementById('sf-ehto').value.trim().toLowerCase();
  if(!malli||kat==='__uusi__'){alert('anna malli ja kategoria');return;}
  const psp=PSP.find(function(x){return malli.indexOf(x)>=0;});
  if(psp&&!confirm('"'+malli+'" on maksunv\u00e4litt\u00e4j\u00e4 ('+psp+') \u2014 s\u00e4\u00e4nt\u00f6 osuisi moniin eri kauppoihin. Tehd\u00e4\u00e4nk\u00f6 silti?')){return;}
  if(korvaa&&SERVER){
    // Muokkaus: vanha sääntö korvataan uudella samassa kohdassa listaa.
    fetch('api/saanto',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({malli:malli,kategoria:kat,tarkenne:tark,ehto:ehto,
                           esikatselu:true,poistaen:korvaa})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        let m='Korvataan  '+korvaa[0].malli+' \u2192 '+korvaa[0].kategoria+
          '  s\u00e4\u00e4nn\u00f6ll\u00e4  '+malli+' \u2192 '+kat+(tark?':'+tark:'')+
          (ehto?' ('+ehto+')':'')+'.'+String.fromCharCode(10)+
          v.muuttuu+' rivi\u00e4 luokittuu uudelleen';
        if(v.suojattu){m+='; '+v.suojattu+' k\u00e4sin-luokiteltua ei muuteta';}
        if(v.esimerkit&&v.esimerkit.length){m+='. Esim: '+v.esimerkit.join(' | ');}
        if(!confirm(m+'. Toteutetaanko?')){return;}
        SF_KORVAA=null;
        toteutaSaanto(malli,kat,tark,ehto,korvaa,'s\u00e4\u00e4nt\u00f6 korvattu \u2713',
                      kysyPakota(v));
      });
    return;
  }
  if(korvaa&&!SERVER){
    MUUT.poistot.push({malli:korvaa[0].malli,kategoria:korvaa[0].kategoria});
    MUUT.saannot.push({malli:malli,kategoria:kat,tarkenne:tark});
    SF_KORVAA=null;paivitaLomakkeenTila();paivitaPalkki();
    return;
  }
  if(SERVER){
    fetch('api/saanto',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({malli:malli,kategoria:kat,tarkenne:tark,ehto:ehto,esikatselu:true})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        const perhe=function(x){return x.malli.indexOf(malli)>=0||malli.indexOf(x.malli)>=0;};
        const korvattavat=(v.estajat||[]).filter(perhe);
        const vieraat=(v.estajat||[]).filter(function(x){return !perhe(x);});
        if(korvattavat.length){
          const lista=korvattavat.map(function(x){return x.malli+' \u2192 '+x.kategoria+' ('+x.rivit+' r.)';}).join('; ');
          let vm='Saman s\u00e4\u00e4nt\u00f6perheen vanhat s\u00e4\u00e4nn\u00f6t est\u00e4v\u00e4t uuden: '+lista+'.';
          if(vieraat.length){vm+=' (Muut p\u00e4\u00e4llekk\u00e4isyydet j\u00e4tet\u00e4\u00e4n rauhaan: '+
            vieraat.map(function(x){return x.malli;}).join(', ')+'.)';}
          if(!confirm(vm+String.fromCharCode(10)+'OK = korvataan ne uudella s\u00e4\u00e4nn\u00f6ll\u00e4 (rivit '+
            'luokitellaan uudelleen). Peruuta = ei tehd\u00e4 mit\u00e4\u00e4n.')){return;}
          const poistaen=korvattavat.map(function(x){return {malli:x.malli,kategoria:x.kategoria};});
          fetch('api/saanto',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({malli:malli,kategoria:kat,tarkenne:tark,esikatselu:true,poistaen:poistaen})})
            .then(function(r){return r.json();}).then(function(v2){
              if(!v2.ok){alert(v2.virhe||'virhe');return;}
              let m2='Korvauksen vaikutus: '+v2.muuttuu+' rivi\u00e4 luokittuu uudelleen';
              if(v2.suojattu){m2+='; '+v2.suojattu+' k\u00e4sin/oletus-luokiteltua ei muuteta';}
              if(v2.estajat&&v2.estajat.length){
                m2+='.'+String.fromCharCode(10)+
                  '\u26a0 HUOM: korvauksenkin j\u00e4lkeen AIKAISEMPI s\u00e4\u00e4nt\u00f6 voittaisi uuden s\u00e4\u00e4nt\u00f6si ('+
                  v2.estajat.map(function(e){return "'"+e.malli+"'";}).join(', ')+
                  ') \u2014 esimerkit n\u00e4ytt\u00e4v\u00e4t mihin rivit OIKEASTI menisiv\u00e4t';
              }
              if(v2.esimerkit&&v2.esimerkit.length){m2+='.'+String.fromCharCode(10)+'Esim: '+v2.esimerkit.join(' | ');}
              if(!confirm(m2+'. Toteutetaanko?')){return;}
              toteutaSaanto(malli,kat,tark,ehto,poistaen,
                v.estajat.length+' s\u00e4\u00e4nt\u00f6\u00e4 korvattu \u2713',kysyPakota(v2));
            });
          return;
        }
        let viesti='S\u00e4\u00e4nt\u00f6 osuu '+v.osuu+' riviin. '+v.muuttuu+
          ' luokittuu uudelleen (joista '+v.avoimia+' avointa saa luokan).';
        if(v.suojattu){viesti+=' '+v.suojattu+' k\u00e4sin/oletus-luokiteltua ei muuteta.';}
        if(v.esimerkit&&v.esimerkit.length){viesti+=' Esim: '+v.esimerkit.join(' | ')+'.';}
        if(!confirm(viesti+' Lis\u00e4t\u00e4\u00e4nk\u00f6 s\u00e4\u00e4nt\u00f6?')){return;}
        toteutaSaanto(malli,kat,tark,ehto,[], 's\u00e4\u00e4nt\u00f6 lis\u00e4tty \u2713',kysyPakota(v));
      });
  }else{
    MUUT.saannot.push({malli:malli,kategoria:kat,tarkenne:tark});paivitaPalkki();
  }
}
function lataaMuutokset(){
  const NL=String.fromCharCode(10);
  let csv='id;kategoria;tarkenne;malli;toiminto'+NL;
  Object.keys(MUUT.rivit).forEach(function(id){
    const m=MUUT.rivit[id];
    csv+=id+';'+m.kategoria+';'+m.tarkenne+';;'+NL;
  });
  MUUT.saannot.forEach(function(s){csv+=';'+s.kategoria+';'+s.tarkenne+';'+s.malli+';'+NL;});
  MUUT.poistot.forEach(function(s){csv+=';'+s.kategoria+';;'+s.malli+';poista'+NL;});
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
  a.download='muutokset.csv';a.click();
  document.getElementById('tila').textContent='muutokset.csv ladattu \u2014 aja: python3 kirjanpito.py opi';
}
function siivoaTarkenne(kat, inp){
  if(!inp||!inp.value||kat==='__uusi__'){return;}
  const lista=TARKKAT[kat]||[];
  if(lista.indexOf(inp.value.trim().toLowerCase())<0){inp.value='';}
}
function tutkiSailyta(fn){
  // Säilytä sivun pystyskrollaus ja puun oma skrollaus DOM-uudelleenrakennuksen yli.
  const y=window.pageYOffset||document.documentElement.scrollTop||0;
  const puu=document.getElementById('tutki-puu');
  const py=puu?puu.scrollTop:0;
  fn();
  // Palauta heti ja uudelleen seuraavalla ruudulla (reflow'n jälkeen), ettei selain hyppää.
  window.scrollTo(0,y);
  if(puu)puu.scrollTop=py;
  if(typeof requestAnimationFrame==='function'){
    requestAnimationFrame(function(){
      window.scrollTo(0,y);
      const p2=document.getElementById('tutki-puu'); if(p2)p2.scrollTop=py;
    });
  }
}
document.addEventListener('toggle',function(ev){
  if(ev.target && ev.target.id==='tutki-details' && ev.target.open){
    tutkiRakennaPuu(); tutkiPiirra();
  }
},true);
document.addEventListener('click',function(ev){
  const nuoli=ev.target.closest('.tutki-nuoli');
  if(nuoli && nuoli.getAttribute('data-toggle')){
    ev.preventDefault();
    tutkiSailyta(function(){ tutkiAvaa(nuoli.getAttribute('data-toggle')); }); return;
  }
  const krivi=ev.target.closest('.tutki-katrivi');
  if(krivi && !ev.target.closest('.tutki-nuoli')){
    ev.preventDefault();
    tutkiSailyta(function(){ tutkiToggle(krivi.getAttribute('data-tkat')); }); return;
  }
  const trivi=ev.target.closest('.tutki-tark');
  if(trivi){
    ev.preventDefault();
    tutkiSailyta(function(){ tutkiToggle(trivi.getAttribute('data-av')); }); return;
  }
  if(ev.target.id==='tutki-tila'){
    ev.preventDefault();
    TUTKI.tila=(TUTKI.tila==='stacked')?'grouped':'stacked';
    document.getElementById('tutki-selite').textContent=
      TUTKI.tila==='stacked'?'pinottu':'rinnakkain';
    tutkiSailyta(tutkiPiirra); return;
  }
  if(ev.target.id==='tutki-tyhjaa'){
    ev.preventDefault();
    TUTKI.valitut=[]; TUTKI.varit={};
    tutkiSailyta(function(){ tutkiPaivitaLamput(); tutkiPiirra(); }); return;
  }
});
document.addEventListener('change',function(ev){
  const el=ev.target;
  if(el.classList&&el.classList.contains('ol-tili')){
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({tili_nimi:el.getAttribute('data-nimi'),tili:el.value})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','tilinumero tallennettu \u2713');});
    return;
  }
  if(el.id==='ol-kausi-loppu'){
    // Näppäimillä kirjoitettu vuosi käy välillä muodossa 0002: odotetaan kokonaista.
    if(el.value>='2000'){olLoppu(el.value);}
    return;
  }
  if(el.id==='ol-otsikko'){
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({otsikko:el.value})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','nimi p\u00e4ivitetty \u2713');});
    return;
  }
  if(el.id==='ol-viikkotark'||el.id==='ol-palautustark'){
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    const runko={};runko[el.id==='ol-viikkotark'?'viikkojako':'palautustarkenteet']=el.value;
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(runko)})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','poiminta p\u00e4ivitetty \u2713');});
    return;
  }
  if(el.id==='ol-kat'){
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    const arvo=el.value;
    if(arvo==='__uusi__'){
      const nimi=prompt('Poimintakategorian nimi:','');
      if(!nimi||!nimi.trim()){paivitaSivu('yhteistalous');return;}
      fetch('api/kategoria',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({nimi:nimi.trim()})})
        .then(function(r){return r.json();}).then(function(v){
          if(!v.ok){alert(v.virhe||'virhe');return;}
          fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({kategoria:nimi.trim()})})
            .then(function(r){return r.json();}).then(function(w){
              if(!w.ok){alert(w.virhe||'virhe');return;}
              paivitaSivu('yhteistalous','kategoria luotu ja kytketty \u2713');});
        });
      return;
    }
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({kategoria:arvo})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','poimintakategoria: '+(arvo||'ei k\u00e4yt\u00f6ss\u00e4')+' \u2713');});
    return;
  }
  if(el.classList&&el.classList.contains('katsel')){
    if(el.value==='__uusi__'){
      const nimi=prompt('Uuden kategorian nimi:');
      if(!nimi||!nimi.trim()){el.value=el.dataset.edellinen||'';return;}
      const n2=nimi.trim();
      if(!SERVER){alert('Uuden kategorian luonti vaatii selaa-tilan.');el.value=el.dataset.edellinen||'';return;}
      fetch('api/kategoria',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({nimi:n2})})
        .then(function(r){return r.json();}).then(function(v){
          if(!v||!v.ok){alert((v&&v.virhe)||'virhe');el.value=el.dataset.edellinen||'';return;}
          KAT.menot.push(n2);
          KAT.menot.sort(function(a,b){return a.toLowerCase()<b.toLowerCase()?-1:1;});
          document.querySelectorAll('select.katsel').forEach(function(s){
            const o=document.createElement('option');o.textContent=n2;
            const g=s.querySelector('optgroup');if(g){g.appendChild(o);}});
          el.value=n2;el.dataset.edellinen=n2;
          if(el.dataset.id&&el.dataset.id.indexOf('__')!==0){tallennaRivi(el.dataset.id);}
        });
      return;
    }
    el.dataset.edellinen=el.value;
    let inp=null;
    if(el.dataset.id==='__saanto__'){inp=document.getElementById('sf-tark');}
    else if(el.dataset.id==='__muok__'){inp=document.getElementById('mk-tark');}
    else if(el.dataset.id==='__massa__'){inp=document.getElementById('massa-tark');}
    else{inp=document.querySelector('.tarkinp[data-id="'+el.dataset.id+'"]');}
    siivoaTarkenne(el.value,inp);
  }
  if(el.id==='sf-malli'){osumalaskuri(el.value,'sf-osuma',0);return;}
  if(el.id==='mk-malli'){osumalaskuri(el.value,'mk-osuma',0);return;}
  if(el.dataset&&el.dataset.id&&el.dataset.id.indexOf('__')!==0){tallennaRivi(el.dataset.id);}
});
document.addEventListener('keydown',function(ev){
  if(ev.key==='Escape'&&ev.target&&ev.target.id==='haku'){
    ev.target.value='';sulje();
  }
});
document.addEventListener('mousedown',function(ev){
  if(ev.shiftKey&&ev.target.closest('#paneeli tr')){ev.preventDefault();}
});
document.addEventListener('click',function(ev){
  if(ev.target.id==='sf-nappi'){lisaaSaanto();return;}
  if(ev.target.id==='massa-nappi'){massaMuuta();return;}
  if(ev.target.id==='kumoa-linkki'){
    ev.preventDefault();
    if(!KUMOA){return;}
    const jono=KUMOA;KUMOA=null;
    if(SERVER){
      fetch('api/muutos',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({rivit:jono})})
        .then(function(r){return r.json();}).then(function(v){
          if(!v.ok){alert(v.virhe||'virhe');return;}
          jono.forEach(soveltaPalautus);
          merkitse(null,'kumottu \u2713 \u2014 '+v.paivitetty+' rivi\u00e4 palautettu');
        });
    }else{
      jono.forEach(function(rp){
        MUUT.rivit[rp.id]={kategoria:rp.kategoria,tarkenne:rp.tarkenne};
        soveltaPalautus(rp);
      });
      paivitaPalkki();
      merkitse(null,'kumottu jonossa \u2713');
    }
    return;
  }
  if(ev.target.id==='massa-tyhjenna'){ev.preventDefault();VALINTA=[];ANKKURI=null;paivitaValinta();return;}
  const rtr=ev.target.closest('#paneeli tr');
  if(rtr&&rtr.id&&rtr.id.indexOf('rivi-')===0&&!ev.target.closest('select,input,a,button,.perus')){
    const id=rtr.id.slice(5);
    const lista=riviLista();
    const idx=lista.indexOf(rtr);
    if(ev.shiftKey&&ANKKURI!==null){
      const a=Math.min(ANKKURI,idx),b=Math.max(ANKKURI,idx);
      VALINTA=lista.slice(a,b+1).map(function(x){return x.id.slice(5);});
    }else if(ev.ctrlKey||ev.metaKey){
      const p=VALINTA.indexOf(id);
      if(p>=0){VALINTA.splice(p,1);}else{VALINTA.push(id);}
      ANKKURI=idx;
    }else{
      VALINTA=(VALINTA.length===1&&VALINTA[0]===id)?[]:[id];
      ANKKURI=idx;
    }
    paivitaValinta();
    return;
  }
  if(ev.target.id==='lataamuutokset'){lataaMuutokset();return;}
  if(ev.target.id==='mk-peru'||ev.target.closest('#mk-peru')){
    ev.preventDefault();
    if(MUOKKAUS){MUOKKAUS.tr.innerHTML=MUOKKAUS.html;MUOKKAUS=null;}
    return;}
  if(ev.target.id==='mk-tallenna'||ev.target.closest('#mk-tallenna')){
    ev.preventDefault();
    if(!MUOKKAUS)return;
    const um=document.getElementById('mk-malli').value.trim().toLowerCase();
    const uk=document.querySelector('.katsel[data-id="__muok__"]').value;
    const ut=document.getElementById('mk-tark').value.trim().toLowerCase();
    const ue=document.getElementById('mk-ehto').value.trim();
    if(!um||uk==='__uusi__'){alert('anna malli ja kategoria');return;}
    if(!SERVER){
      MUUT.poistot.push({malli:MUOKKAUS.vanha.malli,kategoria:MUOKKAUS.vanha.kategoria});
      MUUT.saannot.push({malli:um,kategoria:uk,tarkenne:ut});
      MUOKKAUS.tr.innerHTML=MUOKKAUS.html;MUOKKAUS.tr.classList.add('poistettu');
      MUOKKAUS=null;paivitaPalkki();return;}
    const poistaen=[{malli:MUOKKAUS.vanha.malli,kategoria:MUOKKAUS.vanha.kategoria,
                     ehto:MUOKKAUS.vanha.ehto}];
    fetch('api/saanto',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({malli:um,kategoria:uk,tarkenne:ut,ehto:ue,esikatselu:true,poistaen:poistaen})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        let m='Korvataan  '+MUOKKAUS.vanha.malli+' \u2192 '+MUOKKAUS.vanha.kategoria+
          '  s\u00e4\u00e4nn\u00f6ll\u00e4  '+um+' \u2192 '+uk+(ut?':'+ut:'')+'.'+
          String.fromCharCode(10)+v.muuttuu+' rivi\u00e4 luokittuu uudelleen';
        if(v.suojattu){m+='; '+v.suojattu+' k\u00e4sin-luokiteltua ei muuteta';}
        if(v.esimerkit&&v.esimerkit.length){m+='. Esim: '+v.esimerkit.join(' | ');}
        if(!confirm(m+'. Toteutetaanko?')){return;}
        const trx=MUOKKAUS.tr;
        toteutaSaanto(um,uk,ut,ue,poistaen,'s\u00e4\u00e4nt\u00f6 korvattu \u2713',kysyPakota(v),'saannot');
        trx.innerHTML='<td>'+esc(um)+'</td><td>'+esc(uk+(ut?':'+ut:''))+'</td><td>'+esc(ue)+
          '</td><td class="num">\u2026</td><td class="pikkuteksti">p\u00e4ivit\u00e4 sivu</td>';
        MUOKKAUS=null;
      });
    return;}
  if(ev.target.id==='ol-lisaa'){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    const t=olLomake();
    if(t.virhe){olEsikatselu(true);return;}
    const nappi=ev.target;nappi.disabled=true;
    const runko={kirjaus:{pvm:t.pvm,kuvaus:t.kuvaus,maksaja:t.maksaja,summa:t.summa,
      osallistujat:t.jakajat}};
    const korvaa=document.getElementById('ol-lomake').getAttribute('data-korvaa');
    if(korvaa){runko.kirjaus_korvaa=korvaa;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(runko)})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){nappi.disabled=false;alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous',korvaa?'kirjaus muutettu \u2713':'kirjaus lis\u00e4tty \u2713');
      }).catch(function(err){nappi.disabled=false;alert('ei onnistunut: '+err);});
    return;}
  const okm=ev.target.closest('.olkmuokkaa');
  if(okm){ev.preventDefault();
    const k=JSON.parse(okm.getAttribute('data-k'));
    const lom=document.getElementById('ol-lomake');
    lom.setAttribute('data-korvaa',okm.getAttribute('data-kid'));
    lom.querySelector('input[name="ol-laji"][value="'+(k.summa<0?'hyvitys':'kulu')+'"]').checked=true;
    document.getElementById('ol-kuvaus').value=k.kuvaus;
    document.getElementById('ol-summa').value=Math.abs(k.summa).toFixed(2).replace('.',',');
    document.getElementById('ol-pvm').value=k.pvm;
    document.getElementById('ol-maksaja').value=k.maksaja;
    document.querySelectorAll('.ol-osall').forEach(function(x){
      x.checked=k.osallistujat.indexOf(x.value)>=0;});
    document.getElementById('ol-lisaa').textContent='Tallenna muutos';
    document.getElementById('ol-peru').hidden=false;
    olEsikatselu();lom.scrollIntoView({block:'center'});
    document.getElementById('ol-kuvaus').focus();
    return;}
  if(ev.target.id==='ol-tanaan'){ev.preventDefault();
    olLoppu(ev.target.getAttribute('data-pvm'));return;}
  if(ev.target.id==='ol-peru'){ev.preventDefault();paivitaSivu('yhteistalous');return;}
  if(ev.target.id==='ol-nayta-kaikki'){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({nayta_alku:'',nayta_loppu:''})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous');});
    return;}
  if(ev.target.id==='ol-nayta'){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({nayta_alku:document.getElementById('ol-nayta-alku').value,
        nayta_loppu:document.getElementById('ol-nayta-loppu').value})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','jakso rajattu \u2713');});
    return;}
  if(ev.target.id==='ol-sulje'||ev.target.id==='ol-tasaa'){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    const laskuta=ev.target.id==='ol-sulje';
    const a=document.getElementById('ol-kausi-alku').value;
    const b=document.getElementById('ol-kausi-loppu').value;
    if(!a||!b){alert('anna kauden alku- ja loppup\u00e4iv\u00e4');return;}
    if(!confirm('Suljetaanko kausi '+a+' \u2192 '+b+'?'+(laskuta?
        ' Summat lukitaan ja tulevat maksut kuitataan t\u00e4lle laskulle.':
        ' Kenenk\u00e4\u00e4n ei j\u00e4\u00e4 maksettavaa.'))){return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({sulje_kausi:{alku:a,loppu:b,laskuta:laskuta}})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous',v.viesti||'kausi suljettu \u2713');});
    return;}
  if(ev.target.id==='ol-avaa'){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    if(!confirm('Perutaanko viimeisimm\u00e4n kauden sulkeminen? Sen lasku '+
                'poistuu ja kulut palaavat avoimeen kauteen.')){return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({avaa_kausi:true})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous',v.viesti||'kausi avattu \u2713');});
    return;}
  if(ev.target.id==='ol-vk-lisaa'){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({hyvitys:{kuvaus:document.getElementById('ol-vk-kuvaus').value,
        jasenelta:document.getElementById('ol-vk-jasen').value,
        summa_kk:document.getElementById('ol-vk-summa').value,
        kk_max:document.getElementById('ol-vk-kk').value}})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','vakio lis\u00e4tty \u2713');});
    return;}
  const ops=ev.target.closest('.olpoissulje');
  if(ops){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({poissulje:ops.getAttribute('data-rid')})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','rivi suljettu pois \u2713');});
    return;}
  const oom=ev.target.closest('.olotamukaan');
  if(oom){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({ota_mukaan:oom.getAttribute('data-rid')})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','rivi otettu mukaan \u2713');});
    return;}
  const ov=ev.target.closest('.olvakiopoisto');
  if(ov){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    if(!confirm('Poistetaanko vakio?')){return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({hyvitys_poista:parseInt(ov.getAttribute('data-i'),10)})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','vakio poistettu \u2713');});
    return;}
  const on=ev.target.closest('.olnotemuokkaa');
  if(on){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    if(on.querySelector('input'))return;
    const vanha=on.getAttribute('data-note')||'';
    const sisalto=on.innerHTML;
    const k=document.createElement('input');
    k.type='text';k.className='olnotekentta';k.value=vanha;k.maxLength=200;
    k.placeholder='oma kuvaus';
    on.innerHTML='';on.appendChild(k);k.focus();k.select();
    let valmis=false;
    const lopeta=function(tallenna){
      if(valmis)return; valmis=true;
      const teksti=k.value.trim();
      if(!tallenna||teksti===vanha){on.innerHTML=sisalto;return;}
      on.textContent='tallennetaan\u2026';
      fetch('api/muistiinpano',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({id:on.getAttribute('data-rid'),teksti:teksti})})
        .then(function(r){return r.json();}).then(function(v){
          if(!v.ok){on.innerHTML=sisalto;alert(v.virhe||'virhe');return;}
          on.setAttribute('data-note',v.teksti);
          on.innerHTML='<span class="olnote'+(v.teksti?'':' tyhja')+'">'+
            (v.teksti?v.teksti.replace(/&/g,'&amp;').replace(/</g,'&lt;'):
             'lis\u00e4\u00e4 kuvaus')+'</span>';
        }).catch(function(err){on.innerHTML=sisalto;alert('ei onnistunut: '+err);});
    };
    k.addEventListener('keydown',function(ke){
      if(ke.key==='Enter'){ke.preventDefault();lopeta(true);}
      else if(ke.key==='Escape'){ke.preventDefault();lopeta(false);}});
    k.addEventListener('blur',function(){lopeta(true);});
    return;}
  const op=ev.target.closest('.olpres');
  if(op){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    // Merkki vaihtuu heti ja jää odottavaan tilaan; palvelimen kuittaus tekee
    // siitä pysyvän. Koko sivua ei ladata uudelleen, koska ruudukkoa
    // klikkaillaan monta solua peräkkäin — sen sijaan viikon eurot himmenevät
    // vanhentuneina ja "päivitä eurot" laskee ne uudelleen.
    const m=op.querySelector('.olmerkki')||op;
    const vanhaArvo=op.getAttribute('data-arvo')==='1'?1:0;
    const uusiArvo=vanhaArvo?0:1;
    op.setAttribute('data-arvo',String(uusiArvo));
    m.textContent=uusiArvo?'\u2713':'\u2013';
    op.classList.remove('olvalmis');op.classList.add('olkesken');
    op.closest('tr').querySelectorAll('.olluku').forEach(function(td){
      td.classList.add('olvanha');});
    document.querySelectorAll('#yhteistalous tr:last-child .olluku').forEach(
      function(td){td.classList.add('olvanha');});
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({lasna_vk:op.getAttribute('data-vk'),
        lasna_nimi:op.getAttribute('data-nimi'),lasna_arvo:uusiArvo})})
      .then(function(r){return r.json();}).then(function(v){
        op.classList.remove('olkesken');
        if(!v.ok){
          op.setAttribute('data-arvo',String(vanhaArvo));
          m.textContent=vanhaArvo?'\u2713':'\u2013';
          alert(v.virhe||'virhe');return;}
        op.classList.add('olvalmis');
        const n=document.getElementById('ol-paivita');
        if(n){n.hidden=false;}
        const t=document.getElementById('ol-lasnatila');
        if(t){t.textContent='l\u00e4sn\u00e4olo tallennettu \u2713 \u2014 '+
          'eurot p\u00e4ivittyv\u00e4t napista';}
      }).catch(function(e){
        op.classList.remove('olkesken');
        op.setAttribute('data-arvo',String(vanhaArvo));
        m.textContent=vanhaArvo?'\u2713':'\u2013';
        alert('ei onnistunut: '+e);});
    return;}
  if(ev.target.id==='ol-paivita'){ev.preventDefault();
    paivitaSivu('yhteistalous','l\u00e4sn\u00e4olot p\u00e4ivitetty \u2713');
    return;}
  const od=ev.target.closest('.olpoisto');
  if(od){ev.preventDefault();
    if(!SERVER){alert('Muokkaus vaatii selaa-tilan.');return;}
    if(!confirm('Poistetaanko kirjaus?')){return;}
    fetch('api/olympos',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({kirjaus_poista:od.getAttribute('data-kid')})})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        paivitaSivu('yhteistalous','kirjaus poistettu \u2713');});
    return;}
  const kp=ev.target.closest('.katpoisto');
  if(kp){ev.preventDefault();
    if(!SERVER){alert('Poisto vaatii selaa-tilan.');return;}
    const pkat=kp.getAttribute('data-kat');
    const kd=DATA.kat[pkat]||{};let pn=0;Object.keys(kd).forEach(function(m){pn+=kd[m].length;});
    let korvaava='';
    if(pn>0){
      korvaava=prompt('Kategoriassa "'+pkat+'" on '+pn+' rivi\u00e4 \u2014 anna korvaava kategoria '+
        '(Kategoria tai Kategoria:tarkenne, tai TARKISTA = rivit avoimeksi):','TARKISTA');
      if(korvaava===null||!korvaava.trim()){return;}
    }else if(!confirm('Poistetaanko tyhj\u00e4 kategoria "'+pkat+'"?')){return;}
    fetch('api/kategoria-poista',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({nimi:pkat,korvaava:korvaava.trim()})})
      .then(function(r){return r.json();}).then(function(v){
        if(v.tarvitaan_korvaava){alert('Kategoriassa on '+v.rivit+' rivi\u00e4 \u2014 anna korvaava kategoria.');return;}
        if(!v.ok){alert(v.virhe||'virhe');return;}
        try{sessionStorage.setItem('rahaputki_viesti','kategoria "'+pkat+'" poistettu \u2713'+
          (v.siirretty?' \u2014 '+v.siirretty+' rivi\u00e4 siirretty':''));}catch(err){}
        location.hash='';location.reload();
      });
    return;}
  const sj=ev.target.closest('.saantosija');
  const ss=ev.target.closest('.saantosiirto')||sj;
  if(ss){ev.preventDefault();
    if(!SERVER){alert('J\u00e4rjestely vaatii selaa-tilan (tai muokkaa saannot.csv:t\u00e4 suoraan).');return;}
    const runko=saannonTiedot(ss);
    const n=document.querySelectorAll('.saantorivi').length;
    if(sj){
      const uusiSija=prompt('Siirr\u00e4 s\u00e4\u00e4nt\u00f6 sijaintiin (1\u2013'+n+'):',
        ss.textContent.trim());
      if(uusiSija===null){return;}
      const luku=parseInt(uusiSija,10);
      if(!luku||luku<1){alert('anna numero 1\u2013'+n);return;}
      runko.kohde=luku;
    }else{
      const st=ss.getAttribute('data-suunta');
      if(st==='alkuun'){runko.kohde=1;}
      else if(st==='loppuun'){runko.kohde=n;}
      else{runko.suunta=parseInt(st,10);}
    }
    fetch('api/saanto-siirra',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(runko)})
      .then(function(r){return r.json();}).then(function(v){
        if(!v.ok){alert(v.virhe||'virhe');return;}
        try{sessionStorage.setItem('rahaputki_korosta',runko.malli);}catch(err){}
        paivitaSivu('saannot','j\u00e4rjestys muutettu \u2713'+
          (v.muuttui?' \u2014 '+v.muuttui+' rivi\u00e4 luokittui uudelleen':''));
      });
    return;}
  const sm=ev.target.closest('.saantomuokkaus');
  if(sm){ev.preventDefault();muokkaaRivi(sm.closest('tr'),sm);return;}
  const sp=ev.target.closest('.saantopoisto');
  if(sp){ev.preventDefault();
    const tiedot=saannonTiedot(sp);
    const malli=tiedot.malli,katr=tiedot.kategoria,ehto=tiedot.ehto;
    const kayttoja=sp.closest('tr').getAttribute('data-n')||'0';
    if(!confirm('Poistetaanko s\u00e4\u00e4nt\u00f6  '+malli+' \u2192 '+katr+'  ?'+
      String.fromCharCode(10)+'Se on perusteena '+kayttoja+' rivill\u00e4 \u2014 ne arvioidaan '+
      'uudelleen ja voivat palata avoimiksi. K\u00e4sin luokiteltuja ei muuteta.')){return;}
    const tr=sp.closest('tr');
    if(SERVER){
      fetch('api/saanto-poista',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({malli:malli,kategoria:katr,ehto:ehto})})
        .then(function(r){return r.json();}).then(function(v){
          if(v.ok){paivitaSivu('saannot','s\u00e4\u00e4nt\u00f6 poistettu \u2713 \u2014 '+
            v.muuttui+' rivi\u00e4 arvioitu uudelleen, '+v.avoimeksi+' palasi avoimeksi');}
          else{alert(v.virhe||'virhe');}
        });
    }else{
      MUUT.poistot.push({malli:malli,kategoria:katr});
      tr.classList.add('poistettu');paivitaPalkki();
    }
    return;}
  const sl=ev.target.closest('.saantolinkki');
  if(sl){ev.preventDefault();
    const f=document.getElementById('sf-malli');
    if(f){f.value=sl.getAttribute('data-saaja').toLowerCase();f.scrollIntoView({block:'center'});f.focus();
      osumalaskuri(f.value,'sf-osuma',0);}
    return;}
  const spe=ev.target.closest('#sf-peru');
  if(spe){ev.preventDefault();peruSaantomuokkaus();return;}
  const pr=ev.target.closest('.perus');
  if(pr){
    const pt=pr.getAttribute('title')||'?';
    const ptr=pr.closest('tr');
    if(pr.classList.contains('saantoperus')){
      ev.preventDefault();
      const malli=pt.split(String.fromCharCode(10))[0].split(' \u2192 ')[0].slice(8);
      if(muokkaaSaantoaLomakkeella(malli)){return;}
    }
    if(SERVER&&(pt==='k\u00e4sin'||pt==='oletus')&&ptr&&ptr.id&&ptr.id.indexOf('rivi-')===0){
      if(confirm('peruste: '+pt+String.fromCharCode(10)+
        'Vapautetaanko rivi s\u00e4\u00e4nn\u00f6ille? K\u00e4sin-suoja poistuu ja rivi '+
        'luokittuu heti sen hetken s\u00e4\u00e4nt\u00f6jen mukaan (tai palaa avoimeksi).')){
        vapautaRivi(ptr.id.slice(5));
      }
    }else{merkitse(null,'peruste: '+pt);}
    return;
  }
  const su=ev.target.closest('#psulje');
  if(su){ev.preventDefault();sulje();return;}
  const kb=ev.target.closest('[data-laji]');
  if(kb){kuukausi(kb.getAttribute('data-kkm'), kb.getAttribute('data-laji'));return;}
  const el=ev.target.closest('[data-kat]');
  if(!el)return;
  if(el.closest('#tutki-details'))return;
  if(el.tagName==='A'){ev.preventDefault();}
  avaa(el.getAttribute('data-kat'), el.getAttribute('data-kk')||undefined,
    el.getAttribute('data-tark')||undefined);
});
let HAKU_AJASTIN=null;
document.addEventListener('input',function(ev){
  if(ev.target.id==='haku'){
    if(HAKU_AJASTIN){clearTimeout(HAKU_AJASTIN);}
    const arvo=ev.target.value;
    HAKU_AJASTIN=setTimeout(function(){haku(arvo);},400);
    return;
  }
  if(ev.target.id==='sf-malli'){osumalaskuri(ev.target.value,'sf-osuma');return;}
  if(ev.target.id==='mk-malli'){osumalaskuri(ev.target.value,'mk-osuma');return;}
  if(ev.target.id!=='sf-suodata')return;
  const suodatin=ev.target.value.toLowerCase();
  document.querySelectorAll('#saantotaulu tr.saantorivi').forEach(function(tr){
    tr.style.display=tr.textContent.toLowerCase().indexOf(suodatin)>=0?'':'none';
  });
});
window.addEventListener('beforeunload',function(ev){
  const n=Object.keys(MUUT.rivit).length+MUUT.saannot.length+MUUT.poistot.length;
  if(!SERVER&&n){ev.preventDefault();ev.returnValue='';}
});
window.addEventListener('DOMContentLoaded',function(){
  try{
    const vm=sessionStorage.getItem('rahaputki_viesti');
    if(vm){merkitse(null,vm);sessionStorage.removeItem('rahaputki_viesti');}
  }catch(err){}
  try{
    if(sessionStorage.getItem('rahaputki_budjetti_alkuun')){
      sessionStorage.removeItem('rahaputki_budjetti_alkuun');
      // Selain palauttaa oman vierityksensä vasta latauksen jälkeen, joten
      // alkuun palataan myös sen jälkeen.
      const alkuun=function(){window.scrollTo(0,0);};
      alkuun();
      window.addEventListener('load',function(){setTimeout(alkuun,0);});
    }
  }catch(err){}
  const h=location.hash.slice(1);
  if(h==='yhteistalous'){const d=document.getElementById('yhteistalous');
    if(d){d.open=true;if(d.scrollIntoView){d.scrollIntoView();}}}
  if(h==='saannot'){
    const d=document.getElementById('saannot');
    if(d){d.open=true;
      let km=null;
      try{km=sessionStorage.getItem('rahaputki_korosta');sessionStorage.removeItem('rahaputki_korosta');}catch(err){}
      let loytyi=false;
      if(km){
        document.querySelectorAll('tr.saantorivi').forEach(function(rt){
          if(!loytyi&&rt.getAttribute('data-malli')===km){
            rt.classList.add('korostettu');rt.scrollIntoView({block:'center'});loytyi=true;
          }
        });
      }
      if(!loytyi){d.scrollIntoView();}
    }
  }else if(h.indexOf('haku=')===0){
    const ht=decodeURIComponent(h.slice(5));
    const kentta=document.getElementById('haku');
    if(kentta){kentta.value=ht;}
    haku(ht);
  }else if(h.indexOf('kklaji=')===0){
    const osat=h.split('&');
    kuukausi((osat[1]||'').slice(4), osat[0].slice(7));
  }else if(h.indexOf('kat=')===0){
    const osat=h.split('&');
    const hk=decodeURIComponent(osat[0].slice(4));
    let hkk,htark;
    osat.slice(1).forEach(function(o){
      if(o.slice(0,3)==='kk='){hkk=o.slice(3);}
      else if(o.slice(0,5)==='tark='){htark=decodeURIComponent(o.slice(5));}});
    if(DATA.kat[hk]){avaa(hk,hkk,htark);}
  }
  document.addEventListener('focusin',function(ev){
    const el=ev.target;
    if(!el.classList||!el.classList.contains('tarkinp')){return;}
    let s=null;const ymp=el.closest?el.closest('tr'):null;
    if(ymp){s=ymp.querySelector('select.katsel');}
    if(!s&&el.id==='sf-tark'){s=document.querySelector('.katsel[data-id="__saanto__"]');}
    if(!s&&el.id==='mk-tark'){s=document.querySelector('.katsel[data-id="__muok__"]');}
    if(!s&&el.id==='massa-tark'){s=document.querySelector('.katsel[data-id="__massa__"]');}
    if(!s&&el.dataset.id){s=document.querySelector('.katsel[data-id="'+el.dataset.id+'"]');}
    const dl=document.getElementById('tarklist');dl.innerHTML='';
    const kat=s?s.value:'';
    (TARKKAT[kat]||[]).forEach(function(t){const o=document.createElement('option');o.value=t;dl.appendChild(o);});
  });
  function palvelinSuljettu(){
    if(document.getElementById('suljettu'))return;
    SERVER=false;
    document.getElementById('tila').textContent='selaa-tila p\u00e4\u00e4ttyi';
    window.close();  // toimii vain jos selain on itse avannut t\u00e4m\u00e4n ikkunan
    var d=document.createElement('div');d.id='suljettu';
    d.setAttribute('style','position:fixed;inset:0;z-index:9999;display:flex;'+
      'align-items:center;justify-content:center;background:rgba(0,0,0,.72)');
    d.innerHTML='<div style="background:#fff;color:#222;max-width:30em;padding:2em;'+
      'border-radius:12px;font:16px/1.5 system-ui,sans-serif;text-align:center">'+
      '<h2 style="margin:0 0 .5em">Rahaputki suljettu</h2>'+
      '<p style="margin:0 0 .5em">Selaa-tila p\u00e4\u00e4ttyi, eiv\u00e4tk\u00e4 '+
      'muutokset en\u00e4\u00e4 tallennu.</p>'+
      '<p style="margin:0">Voit sulkea t\u00e4m\u00e4n v\u00e4lilehden.</p></div>';
    document.body.appendChild(d);
  }
  function valvoPalvelinta(){
    // Ctrl-C lopettaa palvelimen, mutta selain j\u00e4\u00e4 auki n\u00e4ytt\u00e4m\u00e4\u00e4n
    // sivua, joka ei en\u00e4\u00e4 tallenna mit\u00e4\u00e4n. Kysyt\u00e4\u00e4n kahden sekunnin
    // v\u00e4lein; kun vastaus j\u00e4\u00e4 kahdesti tulematta, kerrotaan se heti eik\u00e4
    // vasta seuraavan klikkauksen ep\u00e4onnistuessa.
    var hukassa=0;
    setInterval(function(){
      fetch('api/ping',{cache:'no-store'}).then(function(r){
        hukassa=r.ok?0:hukassa+1;
      }).catch(function(){hukassa++;}).then(function(){
        if(hukassa>=2)palvelinSuljettu();
      });
    },2000);
  }
  function lokiPaneeli(){return document.getElementById('ajoloki');}
  function naytaLoki(otsikko){
    var p=lokiPaneeli();p.hidden=false;
    document.getElementById('ajoloki-otsikko').textContent=otsikko;
  }
  function seuraaAjoa(komento,alkaen){
    fetch('api/loki?alkaen='+alkaen,{cache:'no-store'}).then(function(r){return r.json();})
      .then(function(v){
        if(!v.ok)return;
        var teksti=document.getElementById('ajoloki-teksti');
        if(v.rivit.length){teksti.textContent+=v.rivit.join('\\n')+'\\n';
          teksti.scrollTop=teksti.scrollHeight;}
        if(v.kaynnissa){setTimeout(function(){seuraaAjoa(komento,v.seuraava);},700);return;}
        const nimi=komento==='hae'?'Haku':'Tiliotteiden luku';
        naytaLoki(v.virhe?(nimi+' keskeytyi'):(nimi+' valmis'));
        document.getElementById('ajoloki-nappi').hidden=false;
        napitKaytossa(true);
      }).catch(function(){
        // Palvelin katosi kesken ajon — valvoPalvelinta kertoo sen omalla tavallaan.
        napitKaytossa(true);
      });
  }
  function napitKaytossa(paalle){
    ['nappi-hae','nappi-aja'].forEach(function(id){
      const n=document.getElementById(id);
      if(n.classList.contains('pois'))return;  // ei pankkiyhteyttä: pysyy poissa
      n.disabled=!paalle;});
  }
  function kaynnista(komento){
    napitKaytossa(false);
    document.getElementById('ajoloki-teksti').textContent='';
    document.getElementById('ajoloki-nappi').hidden=true;
    naytaLoki(komento==='hae'?'Haetaan pankista…':'Luetaan inbox-kansiota…');
    fetch('api/komento',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({komento:komento})}).then(function(r){return r.json();})
      .then(function(v){
        if(!v.ok){naytaLoki(v.virhe||'ei onnistunut');napitKaytossa(true);return;}
        seuraaAjoa(komento,0);
      }).catch(function(e){naytaLoki('ei onnistunut: '+e);napitKaytossa(true);});
  }
  function eur(n){return (Math.round(n*100)/100).toFixed(2).replace('.',',');}
  function tasmaytysteksti(v){
    if(v.ankkuri===null||v.ankkuri===undefined){
      return 'Pankissa '+eur(v.pankissa)+' \u20ac. Ensimm\u00e4inen t\u00e4sm\u00e4ytys asettaa '+
             'ankkurin \u2014 vertailu alkaa siit\u00e4.';}
    if(v.ero===0){return '\u2713 T\u00e4sm\u00e4\u00e4: pankissa '+eur(v.pankissa)+' \u20ac.';}
    return 'Pankissa '+eur(v.pankissa)+' \u20ac, odotettu '+eur(v.odotettu)+
           ' \u20ac \u2014 ero '+eur(v.ero)+' \u20ac.';
  }
  function tasmayta(tr,idx){
    const solu=tr.lastElementChild;
    solu.textContent='haetaan saldoa\u2026';
    fetch('api/tasmayta',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({idx:idx})}).then(function(r){return r.json();}).then(function(v){
        if(!v.ok){solu.textContent=v.virhe||'ei onnistunut';return;}
        solu.textContent=tasmaytysteksti(v)+(v.varaukset_mukana?
          ' (saldo sis\u00e4lt\u00e4\u00e4 varaukset, ne ovat mukana my\u00f6s vertailussa)':'');
        const b=document.createElement('button');
        b.type='button';b.className='tasmnappi';
        b.textContent=(v.ero===0||v.ankkuri==null)?'Ankkuroi':'Hyv\u00e4ksy ero ja ankkuroi';
        b.onclick=function(){
          solu.textContent='ankkuroidaan\u2026';
          fetch('api/ankkuroi',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({idx:idx})}).then(function(r){return r.json();}).then(function(w){
              solu.textContent=w.ok?('ankkuroitu '+eur(w.pankissa)+' \u20ac'):(w.virhe||'virhe');
            });
        };
        solu.appendChild(document.createTextNode(' '));solu.appendChild(b);
      }).catch(function(e){solu.textContent='ei onnistunut: '+e;});
  }
  document.addEventListener('click',function(ev){
    const n=ev.target.closest('.tasmnappi');
    if(!n||!n.closest('tr[data-tili-idx]'))return;
    if(n.onclick)return;
    ev.preventDefault();
    const tr=n.closest('tr[data-tili-idx]');
    tasmayta(tr,parseInt(tr.getAttribute('data-tili-idx'),10));
  });
  const KUUKAUSI=document.body.getAttribute('data-kuukausi')||'';
  const KUUNIMI=document.body.getAttribute('data-kuunimi')||'t\u00e4lle kuulle';
  function budLataaUudelleen(viesti){
    // Raamin säätämisen jälkeen jäädään budjettiin. Osoitteen tunniste
    // tyhjennetään, ettei aiemmin avattu kategoria aukea uudelleen ja vie
    // mukanaan, ja sivu palautetaan alkuun — budjetti on sivun ensimmäinen
    // osio, joten mitään ei tarvitse etsiä vierittämällä.
    try{
      sessionStorage.setItem('rahaputki_budjetti_alkuun','1');
      if(viesti){sessionStorage.setItem('rahaputki_viesti',viesti);}
    }catch(err){}
    if(location.hash){
      history.replaceState(null,'',location.pathname+location.search);
    }
    location.reload();
  }
  function budPyynto(runko,nappi){
    if(nappi){nappi.disabled=true;}
    fetch('api/budjetti',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(runko)}).then(function(r){return r.json();}).then(function(v){
        if(!v.ok){if(nappi)nappi.disabled=false;alert(v.virhe||'ei onnistunut');return;}
        budLataaUudelleen(v.viesti||'budjetti p\u00e4ivitetty \u2713');
      }).catch(function(e){if(nappi)nappi.disabled=false;alert('ei onnistunut: '+e);});
  }
  function budEditori(kat,rivi,nykyinen,onPoikkeus){
    const vanha=document.querySelector('.bud-editori');
    if(vanha){const oli=vanha.getAttribute('data-kat');vanha.remove();if(oli===kat)return;}
    const d=document.createElement('div');
    d.className='bud-editori';d.setAttribute('data-kat',kat);
    const otsikko=document.createElement('span');
    otsikko.innerHTML='<b>'+kat.replace(/&/g,'&amp;').replace(/</g,'&lt;')+'</b> raami';
    const syote=document.createElement('input');
    syote.type='text';syote.inputMode='decimal';syote.value=nykyinen||'';
    const eur=document.createElement('span');eur.textContent='\u20ac  tallenna:';
    function luku(){
      const n=parseFloat(String(syote.value).replace(',','.').replace(/\\s/g,''));
      if(!isFinite(n)||n<0){alert('anna raami euroina');return null;}
      return n;}
    const kk=document.createElement('button');
    kk.type='button';kk.className='paa';kk.textContent=KUUNIMI+'lle';
    kk.title='vain t\u00e4m\u00e4n kuukauden raami; perusraami s\u00e4ilyy';
    kk.onclick=function(){const n=luku();if(n===null)return;
      budPyynto({kategoria:kat,raami:n,kuukausi:KUUKAUSI},kk);};
    const pysyva=document.createElement('button');
    pysyva.type='button';pysyva.textContent='pysyv\u00e4ksi';
    pysyva.title='muuttaa perusraamin kaikille kuukausille';
    pysyva.onclick=function(){const n=luku();if(n===null)return;
      budPyynto({kategoria:kat,raami:n},pysyva);};
    // Enter tallentaa kuukausiraamin, Esc peruu. Kaksi tallennusnappia on
    // tarkoituksella (kuukausi / pysyvä), joten Enter tekee sen kumman
    // käyttäjä yhdeksän kertaa kymmenestä haluaa.
    syote.addEventListener('keydown',function(ke){
      if(ke.key==='Enter'){ke.preventDefault();kk.click();}
      else if(ke.key==='Escape'){ke.preventDefault();d.remove();}});
    d.appendChild(otsikko);d.appendChild(syote);d.appendChild(eur);
    d.appendChild(kk);d.appendChild(pysyva);
    if(onPoikkeus){
      const pal=document.createElement('button');
      pal.type='button';pal.textContent='palauta perusraami';
      pal.onclick=function(){budPyynto({kategoria:kat,poista:true,kuukausi:KUUKAUSI},pal);};
      d.appendChild(pal);
    }
    if(rivi){
      const pois=document.createElement('button');
      pois.type='button';pois.className='vaara';pois.textContent='poista budjetista';
      pois.onclick=function(){
        if(!confirm(kat+': poistetaanko kategoria budjetista? Kertyv\u00e4n er\u00e4n '+
                    'tiedot s\u00e4ilyv\u00e4t.'))return;
        budPyynto({kategoria:kat,poista:true},pois);};
      d.appendChild(pois);
    }
    const peru=document.createElement('button');
    peru.type='button';peru.textContent='peruuta';
    peru.onclick=function(){d.remove();};
    d.appendChild(peru);
    const ohje=document.createElement('span');
    ohje.className='pikkuteksti';
    ohje.textContent='Enter tallentaa '+KUUNIMI+'lle, Esc peruu. Kuukausiraami '+
      'koskee vain '+KUUNIMI+'ta ja tallentuu omalle rivilleen tiedostoon '+
      'asetukset/budjetti.csv \u2014 perusraami j\u00e4\u00e4 ennalleen.';
    d.appendChild(ohje);
    if(rivi){rivi.parentNode.insertBefore(d,rivi.nextSibling);}
    else{const s=document.getElementById('budjetti');s.appendChild(d);}
    syote.focus();syote.select();
  }
  document.addEventListener('click',function(ev){
    const m=ev.target.closest('.bud-muokkaa');
    if(m){ev.preventDefault();ev.stopPropagation();
      const rivi=m.closest('.bud-rivi');
      budEditori(m.getAttribute('data-bkat'),rivi,rivi.getAttribute('data-raami')||'',
                 !!rivi.querySelector('.bud-poikkeus'));
      return;}
    const l=ev.target.closest('.bud-lisaa');
    if(l){ev.preventDefault();ev.stopPropagation();
      budEditori(l.getAttribute('data-bkat'),null,'',false);}
  });
  const budNappi=document.getElementById('nappi-budjetti');
  if(budNappi)budNappi.addEventListener('click',function(){
    budNappi.disabled=true;budNappi.textContent='Lasketaan\u2026';
    fetch('api/budjetti',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({})}).then(function(r){return r.json();}).then(function(v){
        if(!v.ok){budNappi.disabled=false;budNappi.textContent='Alusta budjetti';
          const s=document.createElement('span');s.className='pikkuteksti';
          s.textContent=' '+(v.virhe||'ei onnistunut');
          budNappi.parentNode.appendChild(s);return;}
        budNappi.textContent='Valmis \u2014 p\u00e4ivitet\u00e4\u00e4n\u2026';
        budLataaUudelleen('budjetti alustettu: '+v.n+' kategoriaa '+
                          v.kuukausia+' t\u00e4yden kuukauden mediaanista \u2713');
      }).catch(function(e){budNappi.disabled=false;
        budNappi.textContent='Alusta budjetti ('+e+')';});
  });
  document.getElementById('nappi-hae').addEventListener('click',function(){kaynnista('hae');});
  document.getElementById('nappi-aja').addEventListener('click',function(){kaynnista('aja');});
  document.getElementById('ajoloki-nappi').addEventListener('click',function(){location.reload();});
  document.getElementById('ajoloki-piilota').addEventListener('click',function(){
    lokiPaneeli().hidden=true;});
  fetch('api/ping').then(function(r){return r.json();}).then(function(v){
    if(v.ok){SERVER=true;
      // Sivun latauksessa asetettu kuittaus ("raami p\u00e4ivitetty") saa n\u00e4ky\u00e4
      // rauhassa; tilarivi palaa oletukseen vasta sen j\u00e4lkeen.
      const t=document.getElementById('tila');
      const oletus='selaa-tila \u2713 muutokset tallentuvat heti';
      if(t.textContent){setTimeout(function(){t.textContent=oletus;},6000);}
      else{t.textContent=oletus;}
      document.getElementById('ajonapit').hidden=false;
      if(budNappi)budNappi.hidden=false;
      document.querySelectorAll('.bud-muokkaa,.bud-lisaa').forEach(function(b){
        b.hidden=false;});
      document.querySelectorAll('.tasmnappi').forEach(function(b){b.hidden=false;});
      document.querySelectorAll('.epnappi').forEach(function(b){b.hidden=false;});
      var nn=document.getElementById('nappi-netto');if(nn)nn.hidden=false;
      valvoPalvelinta();}
  }).catch(function(){
    document.getElementById('tila').textContent=
      'tiedostotila: muokkaukset ker\u00e4t\u00e4\u00e4n ja ladataan muutokset.csv:n\u00e4';
  });
});
</script>"""
    skripti = (skripti.replace("__DATA__", data_js)
               .replace("__KAT__", kat_js)
               .replace("__TARKENTEET__", tarkenteet_js)
               .replace("__TARKKAT__", tarkkat_js)
               .replace("__SAANTOEHDOT__", saantoehdot_js)
               .replace("__SAANTOTIEDOT__", saantotiedot_js))

    sivu = f"""<!DOCTYPE html>
<html lang="fi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Rahaputki — kuukausiraportti</title>
<style>
:root {{ --muste:#26241f; --paperi:#f7f5f0; --vaalea:#eae6dd; --tulo:#2e7d5b; --meno:#b3502d; }}
* {{ box-sizing:border-box }}
body {{ font:15px/1.5 "Iowan Old Style","Palatino Linotype",Georgia,serif; color:var(--muste);
       background:var(--paperi); margin:0; padding:2rem 1rem 4rem; }}
main {{ max-width:980px; margin:0 auto }}
h1 {{ font-size:1.7rem; margin:0 0 .2rem; letter-spacing:.01em }}
h2 {{ font-size:1.05rem; margin:2.2rem 0 .6rem; text-transform:uppercase; letter-spacing:.09em }}
.meta {{ color:#6b665c; margin:0 0 1.4rem }}
svg {{ width:100%; height:auto; display:block }}
.aks {{ font:11px ui-monospace,Menlo,monospace; fill:#6b665c }}
table {{ border-collapse:collapse; width:100%; font-size:.92rem;
         font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace }}
th,td {{ padding:.3rem .55rem; text-align:left; border-bottom:1px solid var(--vaalea) }}
td.num,th {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap }}
.pvm2 {{ white-space:nowrap; color:#6b665c }}
.tili2 {{ color:#a39d92; font-size:.74rem; white-space:nowrap }}
th:first-child,td:first-child {{ text-align:left; font-family:inherit }}
tr.summa td {{ border-top:2px solid var(--muste); font-weight:700 }}
.plus {{ color:var(--tulo) }} .miinus {{ color:var(--meno) }}
text.plus {{ fill:var(--tulo) }} text.miinus {{ fill:var(--meno) }}
.klik {{ cursor:pointer; text-decoration:underline dotted 1px; text-underline-offset:3px }}
.klik:hover {{ background:#efe9df }}
td.num.klik {{ text-decoration:none }}
#paneeli {{ display:none; margin:1rem 0 }}
.pkortti {{ background:#fffdf8; border:1px solid var(--vaalea); border-left:4px solid var(--meno);
            padding:1rem 1.1rem; }}
.privi {{ display:flex; justify-content:space-between; align-items:baseline; gap:1rem; margin-bottom:.5rem }}
.kkots td {{ font-weight:700; background:#f1ede4 }}
.tark {{ color:#6b665c }}
.selite2 {{ color:#a39d92; font-size:.62rem; line-height:1.15; margin-top:.05rem }}
.selite2.tarkselite {{ color:#4a463f; font-size:.78rem }}
#tutki {{ display:flex; gap:1rem; align-items:flex-start; flex-wrap:wrap }}
#tutki-puu {{ flex:0 0 15rem; height:26rem; overflow-y:auto; border:1px solid #d9d3c8;
  border-radius:8px; padding:.5rem .6rem; background:#fbf9f5 }}
#tutki-kuva {{ flex:1 1 26rem; min-width:22rem }}
#tutki-svg {{ min-height:19rem }}
@media (max-width:640px) {{
  body {{ padding:1rem .6rem 3rem }}
  h2 {{ margin:1.6rem 0 .5rem }}
  table {{ font-size:.86rem }}
  .palkki {{ min-width:70px }}
  #tutki {{ flex-direction:column }}
  #tutki-puu {{ flex:1 1 auto; width:100%; height:14rem }}
  #tutki-kuva {{ flex:1 1 auto; width:100%; min-width:0 }}
  #tutki-svg {{ min-height:12rem }}
}}
#tutki-ohjaus {{ display:flex; gap:.5rem; align-items:center; margin-bottom:.4rem; flex-wrap:wrap }}
#tutki-ohjaus button {{ font:inherit; padding:.2rem .6rem; border:1px solid #c9c3b8;
  background:#fff; border-radius:6px; cursor:pointer }}
#tutki-ohjaus button:hover {{ background:#f0ece4 }}
.tutki-katrivi {{ display:flex; align-items:center; gap:.3rem; padding:.1rem 0; cursor:pointer }}
.tutki-katrivi:hover {{ background:#f0ece4 }}
.tutki-nuoli {{ width:1rem; color:#8a857c; user-select:none }}
.tutki-tark {{ margin-left:1.3rem; font-size:.85em; color:#5a554c; cursor:pointer;
  padding:.05rem 0; display:flex; align-items:center; gap:.3rem }}
.tutki-tark:hover {{ background:#f0ece4 }}
.tutki-lammas {{ width:.7rem; height:.7rem; border-radius:2px; display:inline-block; flex:0 0 auto }}
#tutki-legenda {{ display:flex; flex-wrap:wrap; gap:.4rem .8rem; margin-top:.5rem; font-size:.82em }}
#tutki-legenda span {{ display:inline-flex; align-items:center; gap:.3rem }}
.tutki-tark.piilossa {{ display:none }}
.palkki {{ position:relative; background:var(--vaalea); height:10px; min-width:120px; border-radius:5px }}
.palkki .taytto {{ background:var(--tulo); height:100%; border-radius:5px }}
.palkki .taytto.yli {{ background:var(--meno) }}
.palkki i {{ position:absolute; top:-2px; width:2px; height:14px; background:var(--muste) }}
.palkki.tyhja {{ opacity:.35 }}
.budjetti {{ margin:1.4rem 0 1.8rem; padding:1rem 1.1rem 1.2rem; border-radius:14px;
  background:linear-gradient(180deg,#fffdf8,#f6f2e9); border:1px solid #e2dbcb;
  box-shadow:0 1px 2px rgba(38,36,31,.06) }}
.budjetti h2 {{ margin:0 0 .15rem }}
.budjetti-tahti {{ margin:0 0 .9rem; font-size:.82rem; color:#6b6558 }}
.bud-rivi {{ display:grid;
  grid-template-columns:minmax(8rem,13rem) 1fr 3.4rem minmax(14rem,16rem) 1.6rem;
  gap:.55rem; align-items:center; padding:.28rem 0 }}
.bud-nimi {{ font-size:.92rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }}
.bud-palkki {{ position:relative; height:20px; border-radius:10px; overflow:hidden;
  background:linear-gradient(180deg,#e4ded1,#f1ece1);
  box-shadow:inset 0 1px 3px rgba(38,36,31,.22), inset 0 -1px 0 rgba(255,255,255,.7) }}
.bud-tayte {{ position:absolute; top:0; bottom:0; left:0; border-radius:10px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.55), inset 0 -3px 6px rgba(0,0,0,.18);
  transition:width .6s cubic-bezier(.2,.8,.3,1) }}
.bud-tayte.hyva {{ background:linear-gradient(180deg,#6ec69f 0%,#2e7d5b 60%,#25654a 100%) }}
.bud-tayte.lahella {{ background:linear-gradient(180deg,#f0c268 0%,#c08a1e 60%,#a2731a 100%) }}
.bud-tayte.yli {{ background:
  repeating-linear-gradient(135deg,rgba(255,255,255,.16) 0 6px,rgba(0,0,0,.10) 6px 12px),
  linear-gradient(180deg,#c9673f 0%,#a94a29 60%,#8e3d1c 100%) }}
.bud-yli {{ font-size:.85rem; font-weight:bold; color:var(--meno); text-align:left;
  white-space:nowrap }}
.bud-poikkeus {{ font-size:.7rem; color:#8a8271; margin-left:.35rem; letter-spacing:.03em }}
.bud-tyokalu {{ text-align:right }}
.bud-muokkaa, .bud-lisaa {{ font:inherit; font-size:.85rem; line-height:1; padding:.1rem .3rem;
  border:1px solid transparent; border-radius:5px; background:none; color:#8a8271;
  cursor:pointer }}
.bud-muokkaa:hover, .bud-lisaa:hover {{ border-color:#d5cdbc; background:#fff; color:var(--muste) }}
.bud-vailla {{ white-space:nowrap }}
.bud-nimi.klik {{ width:fit-content; max-width:100% }}
.olpres {{ cursor:pointer; text-align:center; user-select:none }}
.olpres .olmerkki {{ display:inline-block; min-width:1.4em; padding:.05rem .25rem;
  border-radius:5px; transition:background .15s, opacity .15s }}
.olpres:hover .olmerkki {{ background:var(--vaalea) }}
.olpres.olkesken .olmerkki {{ opacity:.45; background:var(--vaalea) }}
.olpres.olvalmis .olmerkki {{ background:#d8ecdf; color:#1f5b41 }}
.olluku.olvanha {{ opacity:.35 }}
#ol-paivita {{ font:inherit; font-size:.85rem; padding:.2rem .6rem; border-radius:6px;
  border:1px solid var(--muste); background:#fff; cursor:pointer }}
.ol-aiemmat {{ margin:.5rem 0 }}
.ol-aiemmat summary {{ cursor:pointer; font-size:.9rem; color:#6b665c }}
#yhteistalous th {{ text-align:left }}
#yhteistalous th.num {{ text-align:right }}
#yhteistalous th.kesk {{ text-align:center }}
#yhteistalous h3 {{ margin:2rem 0 .3rem }}
#yhteistalous h4 {{ margin:1rem 0 .3rem }}
#yhteistalous td {{ vertical-align:top }}
.maksukortit {{ display:flex; flex-wrap:wrap; gap:.8rem; margin:.5rem 0 1rem }}
.maksukortti {{ flex:1 1 17rem; border:1.5px solid var(--muste); border-radius:8px;
  padding:.7rem 1rem; background:#fff }}
.maksukortti .paljonko {{ font-size:1.7rem; font-weight:700; line-height:1.25 }}
.maksukortti dl {{ display:grid; grid-template-columns:auto 1fr; gap:.1rem .7rem;
  margin:.3rem 0 0; font-size:.88rem }}
.maksukortti dt {{ color:#6b665c }}
.maksukortti dd {{ margin:0 }}
.koonti .yht {{ color:#6b665c }}
.koonti tr.summa td {{ border-top:1px solid var(--muste) }}
.koonti tr.tulos td {{ font-weight:700; border-top:2px solid var(--muste); background:#f1ede4 }}
.koonti .sana {{ font-weight:400 }}
.ol-taitos {{ margin:.6rem 0 }}
.ol-taitos > summary {{ cursor:pointer; padding:.2rem 0 }}
#ol-asetukset {{ margin-top:2rem; border-top:1px solid var(--vaalea); padding-top:.8rem }}
.ol-asetustaulu {{ width:auto }}
.ol-lomake {{ background:#fff; border:1px solid #e2dbcb; border-radius:8px;
  padding:.8rem 1rem; margin:.4rem 0 1rem }}
.ol-laji {{ display:flex; flex-wrap:wrap; gap:.3rem 1.4rem; margin-bottom:.6rem }}
.ol-kentat {{ display:flex; flex-wrap:wrap; gap:.6rem; margin:.4rem 0 }}
.ol-kentat label {{ display:flex; flex-direction:column; font-size:.85rem; color:#6b665c;
  flex:1 1 8rem }}
.ol-kentat label.lev {{ flex:2 1 14rem }}
#yhteistalous input:not([type=checkbox]):not([type=radio]), #yhteistalous select {{
  font:inherit; font-size:16px; padding:.3rem .45rem; border:1px solid #cfc7b6;
  border-radius:5px; background:#fff; color:var(--muste); max-width:100% }}
.ol-jako {{ display:flex; flex-wrap:wrap; gap:.3rem 1rem; margin:.5rem 0 }}
.ol-esikatselu {{ min-height:1.5em; margin:.5rem 0; font-size:.92rem }}
#yhteistalous button {{ font:inherit; font-size:.9rem; padding:.3rem .8rem; border-radius:6px;
  border:1px solid var(--muste); background:#fff; color:var(--muste); cursor:pointer }}
#yhteistalous button.ol-paa {{ background:var(--muste); color:var(--paperi) }}
.ol-varoitus {{ color:var(--meno); font-size:.88em }}
.ol-pois td {{ opacity:.55 }}
.ol-toiminnot {{ white-space:nowrap }}
.ol-vaiheet li {{ margin:.4rem 0 }}
@media (max-width:640px) {{
  .koonti .yht {{ display:none }}
  #yhteistalous .pkortti {{ padding:.8rem .6rem; overflow-x:auto }}
}}
.olnotemuokkaa {{ text-decoration:none }}
.olnote {{ font-size:.85em; color:#5c574c; border-bottom:1px dotted #c9c3b8 }}
.olnote.tyhja {{ color:#a49d8e; font-style:italic }}
.olnotekentta {{ font:inherit; font-size:.85em; width:16rem; max-width:100%;
  padding:.1rem .3rem; border:1px solid #cfc7b6; border-radius:4px }}
.bud-editori {{ display:flex; gap:.5rem; align-items:center; flex-wrap:wrap;
  margin:.1rem 0 .5rem; padding:.55rem .7rem; border-radius:10px;
  background:#fffdf8; border:1px solid #e2dbcb; font-size:.85rem }}
.bud-editori input {{ font:inherit; width:5.5rem; padding:.2rem .4rem;
  border:1px solid #cfc7b6; border-radius:5px; text-align:right }}
.bud-editori button {{ font:inherit; font-size:.85rem; padding:.25rem .6rem;
  border-radius:6px; border:1px solid var(--muste); background:#fff;
  color:var(--muste); cursor:pointer }}
.bud-editori button.paa {{ background:var(--muste); color:var(--paperi) }}
.bud-editori button.vaara {{ border-color:var(--meno); color:var(--meno) }}
.bud-editori .pikkuteksti {{ flex-basis:100%; margin:.1rem 0 0 }}
.bud-palkki i {{ position:absolute; top:0; bottom:0; width:2px; margin-left:-1px;
  background:rgba(38,36,31,.42); z-index:2 }}
.bud-luvut {{ display:flex; gap:.55rem; align-items:baseline; justify-content:flex-end;
  font-size:.8rem; color:#6b6558; white-space:nowrap }}
.bud-luvut b {{ font-size:1rem; min-width:3.4rem; text-align:right }}
.bud-luvut b.hyva {{ color:var(--tulo) }}
.bud-luvut b.lahella {{ color:#a2731a }}
.bud-luvut b.yli {{ color:var(--meno) }}
.bud-rivi.yhteensa {{ border-top:1px solid #ddd5c4; margin-top:.5rem; padding-top:.6rem }}
.bud-rivi.yhteensa .bud-nimi {{ font-weight:600 }}
.budjetti.tyhja p {{ max-width:44rem }}
.budjetti .rivi {{ display:flex; gap:.7rem; align-items:center; flex-wrap:wrap }}
#nappi-budjetti {{ font:inherit; font-size:.9rem; padding:.45rem 1rem; border-radius:8px;
  border:1px solid var(--muste); background:var(--muste); color:var(--paperi); cursor:pointer }}
#nappi-budjetti:hover:enabled {{ background:#3d3a33 }}
#nappi-budjetti:disabled {{ opacity:.5; cursor:not-allowed }}
button.kevyt {{ font:inherit; font-size:.85em; opacity:.7 }}
button.kevyt:hover {{ opacity:1 }}
@media (max-width:700px) {{
  .bud-rivi {{ grid-template-columns:1fr 3.4rem; gap:.15rem .5rem; padding:.45rem 0 }}
  .bud-nimi, .bud-palkki, .bud-luvut {{ grid-column:1 }}
  .bud-yli {{ grid-row:2; grid-column:2; text-align:right }}
  .bud-tyokalu {{ grid-row:1; grid-column:2 }}
  .bud-luvut {{ justify-content:flex-start }}
}}
.huomio {{ background:#f3e3c8; padding:.6rem .9rem; border-radius:6px }}
.huono {{ color:#b3502d; font-weight:bold }}
/* Sääntötaulu: toimintosarake yhdelle riville, pitkä regex katkeaa —
   muuten rivi venyy kolmen tekstirivin korkuiseksi ja taulu vaakavieritykseen. */
#saantotaulu td:nth-child(2) {{ word-break:break-word; max-width:24rem }}
#saantotaulu td:last-child {{ white-space:nowrap }}
#saantotaulu td:last-child a {{ text-decoration:none }}
#saantotaulu td:last-child a.saantopoisto,
#saantotaulu td:last-child a.saantomuokkaus {{ text-decoration:underline }}
.varaushuomio {{ background:#e6eef5 }}
.perus.saantoperus {{ cursor:pointer; border-bottom:1px dotted #9a8f7d }}
.perus.saantoperus:hover {{ color:#1a5fa8; border-bottom-color:#1a5fa8 }}
#sf-peru {{ margin-left:.4rem; font-size:.8rem }}
.varausmerkki {{ background:#dbe6f0; color:#2c4a63; font-size:.68rem;
                 padding:.05rem .35rem; border-radius:4px; vertical-align:.08em;
                 letter-spacing:.02em }}
tr.varausrivi td {{ background:#f7fafc }}
.pikkuteksti {{ color:#6b665c; font-size:.85rem }}
.tyokalut {{ display:flex; gap:.8rem; align-items:baseline; flex-wrap:wrap; margin:.6rem 0 }}
#ajonapit button, #ajonapit a, #ajoloki button {{ font:inherit; font-size:.85em;
       padding:.2rem .7rem; border:1px solid #c9c3b8; border-radius:5px; background:#fff;
       cursor:pointer; text-decoration:none; color:inherit; display:inline-block }}
#ajonapit button:hover:enabled, #ajonapit a:hover, #ajoloki button:hover {{ background:var(--vaalea) }}
#ajonapit button:disabled {{ opacity:.45; cursor:not-allowed }}
.tasmnappi {{ font:inherit; font-size:.8em; padding:.1rem .5rem; margin-left:.5rem;
       border:1px solid #c9c3b8; border-radius:5px; background:#fff; cursor:pointer }}
.tasmnappi:hover {{ background:var(--vaalea) }}
.uusilinkki {{ margin-left:.4rem; font-size:.85em }}
#ajoloki {{ border:1px solid #c9c3b8; border-radius:8px; background:#fff;
       padding:.7rem .9rem; margin:.6rem 0 }}
#ajoloki-teksti {{ font:12px/1.5 ui-monospace,Menlo,monospace; white-space:pre-wrap;
       max-height:14rem; overflow:auto; margin:.3rem 0 .6rem }}
.katsel {{ font-size:.78rem; max-width:11em }}
.spark svg {{ width:150px; height:34px; display:block }}
.tarkinp {{ font-size:.78rem; width:7em; text-transform:lowercase }}
.minp {{ font-size:.78rem }}
.perus {{ color:#8a857c; cursor:help }}
.saantolinkki {{ font-size:.78rem }}
tr.tallennettu td {{ background:#e4efe7 }}
tr.valittu td {{ background:#e3ddcf }}
#massapalkki {{ display:none; gap:.5rem; align-items:center; flex-wrap:wrap;
  margin:.5rem 0; font-size:.85rem; position:sticky; top:0; z-index:5;
  background:#fffdf8; padding:.4rem 0; border-bottom:1px solid var(--vaalea) }}
#massapalkki button {{ font-size:.82rem }}
#muutospalkki {{ display:none; position:fixed; left:0; right:0; bottom:0; background:var(--muste);
  color:var(--paperi); padding:.6rem 1rem; text-align:center; font-size:.9rem }}
#muutospalkki button {{ font-size:.9rem; margin-left:.8rem }}
#saannot summary, #yhteistalous summary {{ cursor:pointer; margin:2.2rem 0 .6rem }}
#sf-suodata {{ font-size:.85rem; margin:.4rem 0 }}
#haku {{ font-size:.85rem }}
tr.poistettu td {{ text-decoration:line-through; opacity:.5 }}
.sform {{ display:flex; flex-wrap:wrap; gap:.4rem; align-items:center; margin:.6rem 0;
  font-size:.85rem }}
.sform input,.sform select,.sform button {{ font-size:.82rem }}
code {{ font-family:ui-monospace,Menlo,monospace }}
</style></head><body data-kuukausi="{date.today().isoformat()[:7]}" data-kuunimi="{_kuunimi(date.today().isoformat()[:7]).split()[0]}"><main>
<h1>Rahaputki</h1>
<p class="meta">Rahaputki {VERSIO} · päivitetty {date.today().strftime('%d.%m.%Y')} · {len(ledger)} tapahtumaa ·
kategorian nimeä, matriisin solua tai kaavion palkkia klikkaamalla pääset katsomaan ja muokkaamaan rivejä</p>
{huomio}
<div class="tyokalut"><input id="haku" type="search" placeholder="hae tapahtumia… (Esc tyhjentää)" size="26"><span id="tila" class="pikkuteksti"></span><span id="ajonapit" hidden> <button type="button" id="nappi-hae"{hae_pois}>Hae pankkitapahtumat</button> <a href="velho" id="nappi-velho">Yhdistä pankkeihin</a> <button type="button" id="nappi-aja">Lue tiliotteet</button> <a href="netto" id="nappi-netto-tyokalu">Netto-snapshot</a></span></div>
<div id="ajoloki" hidden><div id="ajoloki-otsikko" class="pikkuteksti"></div><pre id="ajoloki-teksti"></pre><button type="button" id="ajoloki-nappi" hidden>Päivitä raportti</button> <button type="button" id="ajoloki-piilota">Piilota</button></div>
<div id="paneeli"></div>
{budjetti_html}
<h2>Tulot ja menot kuukausittain <span class="pikkuteksti">(vihreä = tulot, ruskea = menot, tumma viiva = menojen 3 kk liukuva keskiarvo, % = säästöaste)</span></h2>
{kaavio}
<details id="tutki-details"><summary><h2 style="display:inline">Tutki kategorioita</h2> <span class="pikkuteksti">— valitse puusta kategorioita ja tarkenteita, piirtyvät kuukausien yli omilla väreillään</span></summary>
<div id="tutki">
  <div id="tutki-puu"></div>
  <div id="tutki-kuva">
    <div id="tutki-ohjaus">
      <button id="tutki-tila" data-tila="stacked">Pinottu ↔ Rinnakkain</button>
      <button id="tutki-tyhjaa">Tyhjennä</button>
      <span id="tutki-selite" class="pikkuteksti"></span>
    </div>
    <div id="tutki-svg"></div>
    <div id="tutki-legenda"></div>
  </div>
</div>
</details>
<h2>Koko historia {jakso[0]} – {jakso[1]}</h2>
<div style="overflow-x:auto"><table><tr><th>Kategoria</th><th>Kehitys</th><th>Yhteensä €</th>
<th>Keskim. €/kk</th><th>Mediaani €/kk</th><th>Keskim. €/v</th><th>Trendi €/kk</th></tr>
{koonti_html}</table></div>
<p class="pikkuteksti">Keskiarvot ja mediaanit on laskettu {n_kk} täydeltä kuukaudelta (kuluva kuukausi
ei mukana); Yhteensä-sarake sisältää kaiken. Kehitys-käyrän tumma viiva = 3 kk liukuva keskiarvo.
Mediaani = tyypillinen kuukausi — jos keskiarvo on selvästi mediaania suurempi, kategoria elää
piikeistä (vakuutukset, matkat) ja sitä kannattaa arvioida vuositasolla. Trendi = viimeisen 3 kk
keskiarvo miinus edeltävän 3 kk keskiarvo. {saasto_rivi}Sama taulukko: raportit/yhteenveto_koko.csv.</p>
<details><summary><h2 style="display:inline">{'Edellinen täysi kuukausi ' + kohde[5:] + '/' + kohde[:4] if kohde else 'Edellinen täysi kuukausi'}</h2> <span class="pikkuteksti">— sama vertailu valmiilta kuukaudelta</span></summary>
<div style="overflow-x:auto"><table><tr><th>Kategoria</th><th>Toteuma €</th><th>Raami €</th>
<th>Jäljellä €</th><th>%</th><th></th></tr>
{''.join(rivit_html)}</table></div>
<p class="pikkuteksti">Pystyviiva palkissa = raami. Raamit asetetaan tiedostossa
asetukset/budjetti.csv.</p></details>
{kertyvat_html}
{saldot_html}
<h2>Kategoriat × kuukaudet</h2>
<div style="overflow-x:auto"><table>{''.join(matriisi)}</table></div>
{olympos_html}
{yhteydet_html}
{netto_html}
<details id="saannot"><summary><h2 style="display:inline">Säännöt ({saanto_n} kpl)</h2></summary>
<p class="pikkuteksti">Poisto arvioi säännön luokittelemat rivit uudelleen (voivat palata avoimiksi tai siirtyä toiselle säännölle); käsin luokiteltuja ei kosketa.
Uudet säännöt tehdään porautumisnäkymän lomakkeella.</p>
<input id="sf-suodata" placeholder="suodata sääntöjä…" size="28">
<div style="overflow-x:auto"><table id="saantotaulu"><tr><th>#</th><th>Malli</th><th>Kategoria</th><th>Ehto</th><th>Osuu</th><th>Perusteena</th><th></th></tr>
{saannot_html}</table></div></details>
<p class="pikkuteksti">Sama taulukko Sheets-liitosta varten: raportit/yhteenveto_kk.csv.
Siirrot omien tilien välillä, sijoitukset ja pois-tyyppiset kategoriat eivät ole mukana luvuissa.</p>
<datalist id="tarklist"></datalist>
<div id="muutospalkki"><span id="muutosteksti"></span> <button id="lataamuutokset">Lataa muutokset.csv</button></div>
</main>
{skripti}
</body></html>"""
    return sivu


def cmd_raportti(args):
    cfg = lue_config()
    ledger = lue_ledger()
    n_rev = _korjaa_revolut_selitteet(ledger)
    if n_rev:
        m_u, m_a = uudelleenluokittele_saantorivit(ledger, cfg)
        print(f"Korjattu Revolut-selitteet {n_rev} riviltä; {m_u} luokiteltu uudelleen "
              f"({m_a} palasi avoimeksi).")
    n_per = taydenna_perusteet(ledger, cfg)
    if n_per:
        print(f"Täydennetty luokitteluperuste {n_per} riville.")
    if n_rev or n_per:
        kirjoita_ledger(ledger)
        kirjoita_tarkistettavat(ledger)
    rakenna_raportit(ledger, cfg, kk=(0 if args.kaikki else args.kk))
    print(f"Raportti: {(RAPORTIT / 'raportti.html')}")


RAAMIN_ALARAJA = 20  # alle tämän jäävä mediaani ei ansaitse omaa budjettiriviä


def budjettiehdotus(taulu, kuukaudet, tyypit, kuukausia=12):
    """Raamiehdotus täysien kuukausien mediaanista.

    Mediaani eikä keskiarvo: yksi vuosilasku tai muutto ei saa nostaa raamia
    pysyvästi. Pyöristys kymmeneen euroon, koska raami on päätös eikä mittaus —
    ja 247 euron raami teeskentelee tarkkuutta jota siinä ei ole."""
    tanaan = date.today().isoformat()[:7]
    taydet = [m for m in kuukaudet if m < tanaan][-kuukausia:]
    if len(taydet) < 2:
        return [], taydet
    rivit = []
    for k in sorted((k for k in taulu if tyypit.get(k, "meno") == "meno"),
                    key=lambda k: -statistics.median([taulu[k][m] for m in taydet])):
        med = statistics.median([taulu[k][m] for m in taydet])
        if med < RAAMIN_ALARAJA:
            continue
        rivit.append((k, round(med / 10) * 10))
    return rivit, taydet


def kirjoita_budjetti(rivit, polku=None):
    """Raamit tiedostoon niin, että tiedoston muu sisältö säilyy.

    budjetti.csv:ssä on raamien lisäksi kertyvät erät (tavoite, eräpäivä,
    kertynyt) ja mahdollisesti käyttäjän omia sarakkeita. Ehdotus koskee vain
    kk_raami-saraketta, joten kaikki muu luetaan ja kirjoitetaan takaisin
    sellaisenaan — muuten yksi napinpainallus pyyhkisi vuosilaskujen
    korvamerkinnät."""
    polku = polku or BUDJETTI
    kentat, vanhat = _budjetti_rivit(polku)
    jaljella = {nimi: arvo for nimi, arvo in rivit}
    ulos = []
    for r in vanhat:
        rivi = {k: (r.get(k) or "") for k in kentat}
        nimi = siisti(str(r.get("kategoria", "") or ""))
        if nimi in jaljella and not siisti(str(r.get("kuukausi", "") or "")):
            rivi["kk_raami"] = jaljella.pop(nimi)
        ulos.append(rivi)
    for nimi, arvo in rivit:
        if nimi in jaljella:
            del jaljella[nimi]
            ulos.append(dict({k: "" for k in kentat},
                             kategoria=nimi, kk_raami=arvo))
    _budjetti_talleta(kentat, ulos, polku)


def cmd_budjetti(args):
    cfg = lue_config()
    ledger = lue_ledger()
    kuukaudet, taulu, tulot, menot = koosta(ledger, cfg)
    tanaan = date.today().isoformat()[:7]
    taydet = [m for m in kuukaudet if m < tanaan][-12:]
    if len(taydet) < 2:
        print("Tarvitaan vähintään kaksi täyttä kuukautta dataa ennen raamiehdotusta.")
        return
    rivit, taydet = budjettiehdotus(taulu, kuukaudet, cfg["kategoriat"])
    print(f"Ehdotus {len(taydet)} täyden kuukauden mediaanista ({taydet[0]}…{taydet[-1]}):\n")
    for k, ehdotus in rivit:
        print(f"  {k:<24} {fmt_eur(ehdotus):>10} €/kk")
    polku = ASETUKSET / "budjetti_ehdotus.csv"
    kirjoita_budjetti(rivit, polku)
    print(f"\nTallennettu: asetukset/{polku.name} — kopioi haluamasi rivit "
          "tiedostoon asetukset/budjetti.csv (ja muokkaa vapaasti).")


def cmd_kurkista(args):
    polku = Path(args.tiedosto)
    if not polku.exists():
        polku = INBOX / args.tiedosto
    teksti, enc = lue_teksti(polku)
    rivit = teksti.splitlines()
    erotin = ";" if rivit[0].count(";") >= rivit[0].count(",") else ","
    print(f"Tiedosto : {polku}\nEnkoodaus: {enc}\nErotin   : '{erotin}'\nOtsikot  :")
    for o in next(csv.reader([rivit[0]], delimiter=erotin)):
        print(f"  - {o}")
    cfg = lue_config()
    nimi, _ = tunnista_lahde(next(csv.reader([rivit[0]], delimiter=erotin)), cfg)
    print(f"Tunnistettu lähde: {nimi or 'EI TUNNISTETTU — lisää lähde config.json:iin yllä olevilla sarakenimillä'}")
    print("\nEnsimmäiset rivit:")
    for r in rivit[1:4]:
        print(f"  {r[:160]}")


def cmd_luokittele(args):
    """Aja säännöt uudelleen koko pääkirjalle (esim. saannot.csv:n käsimuokkauksen
    jälkeen). Käsin- ja oletus-luokiteltuja ei siirretä — niiden pakottamiseen
    käytä selaimen sääntölomaketta."""
    cfg = lue_config()
    ledger = lue_ledger()
    muuttui, avoimeksi = uudelleenluokittele_saantorivit(ledger, cfg)
    if not muuttui and not avoimeksi:
        print("Säännöt ajettu — mikään rivi ei muuttunut (käsin/oletus-rivejä ei siirretä).")
        return
    kirjoita_ledger(ledger)
    kirjoita_tarkistettavat(ledger)
    rakenna_raportit(ledger, cfg, kk=13)
    print(f"Säännöt ajettu: {muuttui} riviä luokittui uudelleen, {avoimeksi} palasi avoimeksi.")
    print("Huom: käsin (✎) ja oletus (◦) -rivejä ei siirretä — pakotus selaimen sääntölomakkeella.")


def cmd_siivoa_kopiot(args):
    """Poista rivit, jotka tulivat tiedostonimen '(1)'-kopiosta ja joilla on
    vastinpari alkuperäisestä lähteestä (sama tili+pvm+summa+saaja)."""
    ledger = lue_ledger()
    kopio_re = re.compile(r"\s\(\d+\)(?=\.\w+$|$)")
    avaimet_alkup = Counter()
    for r in ledger:
        if not kopio_re.search(r.get("lahde", "")):
            avaimet_alkup[avain(r["tili"], r["pvm"], float(r["summa"]), r["saaja"])] += 1
    poistetaan, kaytetty = [], Counter()
    for r in ledger:
        if not kopio_re.search(r.get("lahde", "")):
            continue
        av = avain(r["tili"], r["pvm"], float(r["summa"]), r["saaja"])
        if kaytetty[av] < avaimet_alkup[av]:
            kaytetty[av] += 1
            poistetaan.append(r)
    if not poistetaan:
        print("Kopiolähteiden tuplarivejä ei löytynyt — mitään ei muutettu.")
        return
    print(f"Poistetaan {len(poistetaan)} kopiolähteestä tuotua tuplariviä:")
    kuut = Counter((r["pvm"][:7], r["tili"]) for r in poistetaan)
    for (kk, tili), n in sorted(kuut.items()):
        summa = sum(float(r["summa"]) for r in poistetaan if r["pvm"][:7] == kk and r["tili"] == tili)
        print(f"  {kk} {tili:14} {n:>3} riviä {summa:>10.2f} €")
    idt = {id(r) for r in poistetaan}
    ledger[:] = [r for r in ledger if id(r) not in idt]
    cfg = lue_config()
    kirjoita_ledger(ledger)
    kirjoita_tarkistettavat(ledger)
    rakenna_raportit(ledger, cfg, kk=13)
    print(f"Valmis — pääkirjassa nyt {len(ledger)} riviä (varmuuskopio kansiossa data/varmuuskopiot).")


# Korttitilin nimessä on aina jokin näistä: velho antaa luottokorttitilille
# nimen "<pankki> kortti" ja lasku-PDF:n Tili-sarake on kortin oma nimi.
KORTTISANAT = ("kortti", "visa", "mastercard", "luotto", "credit", "amex")

# Sen verran korttien ehtoja kuin niitä voi tietää etukäteen. Eräpäivä ja
# minimierä ovat kortin sopimuksesta, eikä niitä näe pääkirjasta; maksu_avaimet
# kertoo, miltä laskun maksu näyttää maksavan tilin otteella. Tuntematon kortti
# pärjää ilman: silloin rivi kertoo velan muttei eräpäivää. Omat lisäykset
# menevät configiin ("kortit"), eivät tänne — tämä tiedosto vaihtuu
# päivityksessä, eikä kenenkään korttinumero kuulu jaettuun koodiin.
KORTIT_SPEC = {
    "OP-kortti": {"era_paiva": "loppu", "minimi_pct": 2,
                  "maksu_avaimet": ["vähittäisasiakkaat"]},
    "S-Pankki Visa": {"era_paiva": 15, "minimi_pct": 4,
                      "maksu_avaimet": ["s-pankki visa", "visa credit", "visa-luotto",
                                        "luoton maksu", "s-pankki oyj"]},
}


def korttitilit(ledger):
    """Käytössä olevat korttitilit pääkirjasta, esiintymisjärjestyksessä.

    Erillistä luetteloa korteista ei ylläpidetä: kortti on käytössä silloin kun
    sillä on rivejä. Näin Nordea-asiakas saa oman korttinsa eikä kenenkään
    muun."""
    nimet = []
    for r in ledger:
        nimi = str(r.get("tili") or "")
        if nimi and nimi not in nimet and any(sana in normalisoi(nimi) for sana in KORTTISANAT):
            nimet.append(nimi)
    return nimet


def korttien_speksit(ledger, cfg=None):
    """Korttitili -> ehdot. Configin "kortit"-osio voittaa sisäänrakennetut."""
    omat = (cfg or {}).get("kortit") or {}
    kortit = {}
    for nimi in korttitilit(ledger):
        speksi = {"era_paiva": None, "minimi_pct": 2, "maksu_avaimet": []}
        speksi.update(KORTIT_SPEC.get(nimi, {}))
        if isinstance(omat.get(nimi), dict):
            speksi.update(omat[nimi])
        kortit[nimi] = speksi
    return kortit


def kortti_summat(ledger, kortit=None):
    """Kortti -> (maksut_kk, tuodut_kk) täsmäytystä varten.

    Maksuja etsitään kaikilta muilta kuin korttitileiltä: laskun voi maksaa
    miltä tililtä tahansa, ja kortilta kortille ei makseta."""
    kortit = korttien_speksit(ledger) if kortit is None else kortit
    korttinimet = set(kortit)
    tulos = {}
    for nimi, k in kortit.items():
        maksut = defaultdict(float)
        tuodut = defaultdict(lambda: [0, 0.0])
        for r in ledger:
            summa = float(r["summa"])
            if r["tili"] == nimi:
                t = tuodut[r["pvm"][:7]]
                t[0] += 1
                t[1] += -summa
            elif k["maksu_avaimet"] and summa < 0 and r["tili"] not in korttinimet:
                teksti = normalisoi(f"{r['saaja']} {r['selite']}")
                if any(a in teksti for a in k["maksu_avaimet"]):
                    maksut[r["pvm"][:7]] += -summa
        tulos[nimi] = (maksut, tuodut)
    return tulos


def cmd_tarkista_kortit(args):
    """Täsmäytä korttilaskujen maksut tileillä vs. tuodut korttirivit."""
    ledger = lue_ledger()
    summat = kortti_summat(ledger)
    if not summat:
        print("Pääkirjassa ei ole korttitilejä — ei mitään täsmäytettävää.")
        return
    kaikki_kk = sorted({r["pvm"][:7] for r in ledger})
    for nimi, (maksut, tuodut) in summat.items():
        print(f"\n═══ {nimi} ═══")
        if not maksut:
            print("  laskun maksua ei tunnisteta maksavan tilin otteelta — lisää kortin "
                  "maksu_avaimet configin \"kortit\"-osioon, tai yhdistä kortti pankkiin, "
                  "jolloin saldo kertoo velan ilman arvailua.")
        m_yht = t_yht = 0.0
        print(f"  {'kuukausi':10} {'maksettu €':>11} {'tuotu € (rivit)':>18}   huomio")
        for m in kaikki_kk:
            mk = maksut.get(m, 0.0)
            tn, ts = tuodut.get(m, [0, 0.0])
            m_yht += mk
            t_yht += ts
            huomio = ""
            edell = kaikki_kk[kaikki_kk.index(m) - 1] if kaikki_kk.index(m) > 0 else ""
            if mk > 0 and tn == 0 and tuodut.get(edell, [0, 0])[0] == 0:
                huomio = "⚠ maksu ilman tuotuja ostoja — lasku-PDF ajamatta?"
            elif tn > 0 and mk == 0:
                huomio = "(ostoja tuotu; lasku maksettaneen myöhemmin)"
            if mk or tn:
                print(f"  {m:10} {mk:>11.2f} {ts:>10.2f} ({tn:>3})   {huomio}")
        ero = m_yht - t_yht
        print(f"  {'YHTEENSÄ':10} {m_yht:>11.2f} {t_yht:>14.2f}")
        if abs(ero) > 5:
            print(f"  → täsmäyttämättä {ero:,.2f} € — noin tämän verran laskuja on vielä "
                  f"tuomatta (tai avointa saldoa).".replace(",", " "))
        else:
            print("  ✓ maksut ja tuodut rivit täsmäävät (±5 €).")
    print("\nHuom: laskutuskausi ei ole kalenterikuukausi, joten kuukausirivit ovat "
          "suuntaa-antavia — YHTEENSÄ-rivin erotus on luotettava mittari.")


# ------------------------------------------------------ netto-omaisuus
#
# Netto-snapshot: yksi rivi Google Sheets -taulukon Netto-välilehdelle ja sama
# välilehti peilattuna tiedostoon data/netto.csv. Kadenssi on tarkoituksella
# harva — kuukausia, ei päiviä — joten tässä ei ole ajastusta eikä käyrää,
# vain rivi kerrallaan ja aina niin, että rivi näytetään ennen kirjoitusta.
#
# Taulukon rakenne on käyttäjän oma eikä sitä muuteta täältä: otsikot
# tarkistetaan joka ajolla, rivejä ei poisteta, muihin välilehtiin ei kosketa.

NETTO_CSV = DATA / "netto.csv"
NETTO_VALILEHTI = "Netto"
NETTO_SARAKKEITA = 27
# Otsikkorivi on käyttäjän oma, ja siinä on hänen lainanantajiaan ja
# työnantajiaan nimeltä. Oikeat nimet ovat siksi asetuksissa (netto.otsikot),
# eivät tässä julkisessa koodissa; tämä lista on rakenne ja yleisnimet.
# Sarakkeiden roolit ovat paikan mukaan: A=0 … K=10 ovat varat C–K (2–10),
# velat L–W (11–22), laskentasarakkeet B (1) sekä X, Y, Z, AA (23–26).
# E (4) on krypto ja I (8) välittäjän salkku (IBKR Flex); muut lähteet
# kohdistetaan sarakkeen nimellä asetuksissa.
NETTO_OTSIKOT = ["Pvm", "Netto-omaisuus", "Pankkitili", "Muut sijoitukset",
                 "Krypto", "Rahastot", "Revolut",
                 "Yritys kassa", "Yritys osakesalkku", "Yritys rahastot",
                 "Yritys muut", "Asuntolaina", "Yhtiölaina", "Opintolainat",
                 "Sukulaislaina", "Muu laina", "Yrityksen luotot", "Omat luotot",
                 "Luottokortti 1", "Luottokortti 2", "Luottokortti 3", "Autolaina",
                 "Muu velka", "Plus", "Miinus",
                 "Asunto/autopaikka koko omaisuudesta",
                 "Net gearing = nettovelkaantumisaste"]
NETTO_VARAT = range(2, 11)
NETTO_VELAT = range(11, 23)
NETTO_LASKETUT = (1, 23, 24, 25, 26)
NETTO_SYOTETTAVAT = range(2, 23)
# Pankkihaun tilit → taulukon sarake. Velkasarakkeissa (L–W) pankin saldo
# käännetään velaksi: kortin -512,30 on taulukossa 512,30.
NETTO_TILIKARTTA = {"Pankkitili": ["OP-tili", "S-Pankki"], "Revolut": ["Revolut"],
                    "Luottokortti 2": ["OP-kortti"], "Luottokortti 3": ["S-Pankki Visa"]}
# Sarakkeet, joihin pankkihaku antaa vain vihjeen eikä arvoa: Revolutissa
# olennaista ovat sijoitukset (osakkeet, rahastot), joita PSD2-rajapinta ei
# näe — se näkee vain maksutilin. Saldo näytetään, kenttä täytetään käsin.
# Omat sarakkeet ja tekstit: netto.vihjesarakkeet.
NETTO_VIHJESARAKKEET = {"Revolut": "sijoitukset (osakkeet, rahastot) eivät "
                                   "tule rajapinnasta — katso Revolut-sovelluksesta"}
# Lainat-välilehti: velkasummat luetaan otsikkosolun alta, ei kiinteästä
# solusta, jotta rivin lisäys välilehdelle ei siirrä lukua vääräksi.
NETTO_LAINAT = {"valilehti": "Lainat", "paivitetty": "Tilanne päivitetty",
                "sarakkeet": {"Yrityksen luotot": "Yhteensä yrityksen nettovelkaa ulos",
                              "Omat luotot": "Yhteensä omaa nettovelkaa ulos"}}
# Pankin saldo kelpaa snapshotiin vain tuoreena. Vanhaa lukua ei käytetä
# hiljaa: silloin taulukkoon menisi kuukauden takainen saldo tämän päivän
# päivämäärällä, eikä kukaan huomaisi.
NETTO_SALDO_VANHENEE_PV = 3
PALVELUTILI = ASETUKSET / "google-palvelutili.json"
NETTO_ENV = ASETUKSET / "netto.env"
# Osoitteet voi ohittaa ympäristömuuttujalla vain testausta varten: kehitys
# ajetaan hiekkalaatikossa paikallista valetaulukkoa vasten, jotta oikeaan
# taulukkoon ei kirjoiteta riviäkään ennen kuin koodi on nähty toimivaksi.
SHEETS_API = (os.environ.get("RAHAPUTKI_SHEETS_API")
              or "https://sheets.googleapis.com/v4/spreadsheets")
GOOGLE_TOKEN_URL = (os.environ.get("RAHAPUTKI_GOOGLE_TOKEN")
                    or "https://oauth2.googleapis.com/token")
KRAKEN_API = os.environ.get("RAHAPUTKI_KRAKEN_API") or "https://api.kraken.com"
IBKR_FLEX = (os.environ.get("RAHAPUTKI_IBKR_FLEX")
             or "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService")
# cloudflare-eth.com vastasi eth_getBalanceen "Internal error" 28.10.2026;
# publicnode on toiminut. Oman RPC:n voi antaa lompakon "rpc"-kentässä.
ETH_RPC = "https://ethereum-rpc.publicnode.com"
ZKSYNC_RPC = "https://mainnet.era.zksync.io"
BTC_API = os.environ.get("RAHAPUTKI_BTC_API") or "https://blockstream.info/api"
# Seligsonin rahastojen päiväarvot ovat julkisia CSV-tiedostoja, yksi per
# rahasto ("28.10.2026;16,9050"). Omia omistuksia ei saa mistään rajapinnasta,
# joten osuusmäärät pidetään asetuksissa ja arvo lasketaan tässä.
SELIGSON_ARVOT = os.environ.get("RAHAPUTKI_SELIGSON") or "https://www.seligson.fi/graafit"
NETTO_RAHASTOARVO_VANHENEE_PV = 7
# wstETH on Lidon kääritty stETH: yksi wstETH vastaa stEthPerToken() ETH:tä,
# eikä sille ole omaa euro-paria Krakenissa. Arvo lasketaan ETH:n kautta.
WSTETH_STETH_PER_TOKEN = "0x035faf82"
STARKNET_RPC = "https://starknet-mainnet.public.blastapi.io/rpc/v0_7"
# Starknetin ETH-token ja balanceOf-funktion valitsin (starknet_keccak("balanceOf")).
STARKNET_ETH = "0x049d36570d4e46f48e99674bd3fcc84644ddd6b96f7c741b1562b82f9e004dc7"
STARKNET_BALANCEOF = "0x2e4263afad30923c891518314c3c95dbe830a16874e8abc5777a9a20b54c76e"


class NettoVirhe(ValueError):
    """Netto-snapshotin keskeytys: syy on käyttäjälle sellaisenaan kerrottava."""


def netto_otsikot(cfg):
    """Taulukon odotettu otsikkorivi: käyttäjän oma (netto.otsikot) tai
    yleisnimet. Pituuden on oltava 27 — muuten rakenne ei ole tämä."""
    omat = _netto_cfg(cfg).get("otsikot")
    if not omat:
        return list(NETTO_OTSIKOT)
    if not isinstance(omat, list) or len(omat) != NETTO_SARAKKEITA:
        raise NettoVirhe(f"netto.otsikot: pitää olla {NETTO_SARAKKEITA} nimeä (A–AA), "
                         f"on {len(omat) if isinstance(omat, list) else '?'}")
    return [siisti(str(o)) for o in omat]


def netto_otsikkoaliakset(cfg):
    """Vanhat sarakenimet, jotka kelpaavat vielä: {"E": ["Krypto (vanha)"]}.
    Nimenvaihto taulukossa ei saa kaataa konetta, jolla on vanha asetus."""
    tulos = {}
    for kirjain, nimet in (_netto_cfg(cfg).get("otsikkoaliakset") or {}).items():
        n = 0
        for c in str(kirjain).strip().upper():
            n = n * 26 + (ord(c) - 64)
        if nimet:
            tulos[n - 1] = tuple(siisti(str(x)) for x in
                                 (nimet if isinstance(nimet, list) else [nimet]))
    return tulos


def _netto_cfg(cfg):
    return (cfg or {}).get("netto") or {}


def _sarakekirjain(i):
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    i += 1
    while i:
        i, j = divmod(i - 1, 26)
        s = chr(65 + j) + s
    return s


def _netto_env():
    """Krakenin ja IBKR:n tunnukset ympäristöstä tai asetukset/netto.env:stä."""
    arvot = {k: os.environ.get(k, "") for k in
             ("KRAKEN_API_KEY", "KRAKEN_API_SECRET", "IBKR_FLEX_TOKEN",
              "IBKR_FLEX_QUERY_ID")}
    if NETTO_ENV.is_file():
        for rv in NETTO_ENV.read_text(encoding="utf-8").splitlines():
            if "=" in rv and not rv.lstrip().startswith("#"):
                k, _, v = rv.partition("=")
                if k.strip() in arvot and not arvot[k.strip()]:
                    arvot[k.strip()] = v.strip()
    return arvot


def _netto_luku(arvo):
    """Solun tai lomakkeen arvo luvuksi; None jos tyhjä."""
    if arvo is None or isinstance(arvo, bool):
        return None
    if isinstance(arvo, (int, float)):
        return round(float(arvo), 2)
    s = str(arvo).strip()
    if not s or s.startswith("="):
        return None
    try:
        return parsi_summa(s)
    except ValueError:
        return None


def _netto_tyhja(arvo):
    return arvo is None or (isinstance(arvo, str) and not arvo.strip())


def _netto_pvm(solu):
    """Pvm-solu päivämääräksi: 'd.M.yyyy' tai Sheetsin sarjanumero."""
    if isinstance(solu, (int, float)) and not isinstance(solu, bool):
        return date(1899, 12, 30) + timedelta(days=int(solu))
    try:
        return parsi_pvm(str(solu or ""))
    except ValueError:
        return None


def _netto_pvm_teksti(d):
    return f"{d.day}.{d.month}.{d.year}"


# --- Google Sheets palvelutilillä ---------------------------------------

_GOOGLE_TOKEN = {"token": "", "vanhenee": 0.0}


def google_token(scope="https://www.googleapis.com/auth/spreadsheets"):
    """Palvelutilin pääsytunnus: RS256-JWT allekirjoitetaan avaintiedoston
    yksityisavaimella ja vaihdetaan tunnukseen. Sama pyjwt + cryptography
    kuin Enable Bankingissa, ei Googlen omaa kirjastoa."""
    if _GOOGLE_TOKEN["token"] and time.time() < _GOOGLE_TOKEN["vanhenee"]:
        return _GOOGLE_TOKEN["token"]
    if not PALVELUTILI.is_file():
        raise NettoVirhe(f"palvelutilin avainta ei ole: {PALVELUTILI} "
                         "(ks. OHJE.md, Netto-omaisuus)")
    try:
        import jwt
    except ImportError:
        raise NettoVirhe("asenna ensin: pip install pyjwt cryptography")
    import urllib.parse
    import urllib.request
    import urllib.error
    with open(PALVELUTILI, encoding="utf-8") as f:
        tili = json.load(f)
    if not tili.get("client_email") or not tili.get("private_key"):
        raise NettoVirhe(f"{PALVELUTILI.name} ei näytä palvelutilin avaimelta "
                         "(client_email / private_key puuttuu)")
    nyt = int(time.time())
    vaite = jwt.encode({"iss": tili["client_email"], "scope": scope,
                        "aud": GOOGLE_TOKEN_URL, "iat": nyt, "exp": nyt + 3600},
                       tili["private_key"], algorithm="RS256")
    runko = urllib.parse.urlencode(
        {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
         "assertion": vaite}).encode()
    req = urllib.request.Request(GOOGLE_TOKEN_URL, data=runko, headers={
        "Content-Type": "application/x-www-form-urlencoded"})
    alku = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30, context=_ssl_konteksti()) as v:
            vastaus = json.loads(v.read().decode())
    except urllib.error.HTTPError as e:
        teksti = ""
        try:
            teksti = e.read().decode()[:300]
        except OSError:
            pass
        pankkiloki("POST google-token", "google", "virhe", e.code, time.time() - alku,
                   len(teksti), teksti)
        raise NettoVirhe(f"Google ei antanut pääsytunnusta ({e.code}): {teksti}") from e
    except OSError as e:
        pankkiloki("POST google-token", "google", "katkos", "", time.time() - alku,
                   None, str(e))
        raise _verkkovirhe(e) from e
    pankkiloki("POST google-token", "google", "ok", 200, time.time() - alku)
    _GOOGLE_TOKEN.update(token=vastaus.get("access_token", ""),
                         vanhenee=time.time() + int(vastaus.get("expires_in", 3600)) - 60)
    if not _GOOGLE_TOKEN["token"]:
        raise NettoVirhe("Google vastasi ilman access_tokenia")
    return _GOOGLE_TOKEN["token"]


def _sheets_kutsu(menetelma, polku, runko=None):
    import urllib.request
    import urllib.error
    data = json.dumps(runko).encode() if runko is not None else None
    req = urllib.request.Request(SHEETS_API + polku, data=data, method=menetelma,
                                 headers={"Authorization": f"Bearer {google_token()}",
                                          "Content-Type": "application/json"})
    import urllib.parse
    kohde = "sheets " + urllib.parse.unquote(polku.partition("?")[0].rpartition("/")[2])[:40]
    toiminto = f"{menetelma} sheets"
    alku = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30, context=_ssl_konteksti()) as v:
            vastaus = v.read()
            pankkiloki(toiminto, kohde, "ok", v.status, time.time() - alku, len(vastaus))
            return json.loads(vastaus.decode() or "{}")
    except urllib.error.HTTPError as e:
        teksti = ""
        try:
            teksti = e.read().decode()[:300]
        except OSError:
            pass
        pankkiloki(toiminto, kohde, "virhe", e.code, time.time() - alku, len(teksti), teksti)
        vihje = ""
        if e.code == 403:
            vihje = (" — onko taulukko jaettu palvelutilin sähköpostille "
                     "muokkausoikeuksin?")
        elif e.code == 404:
            vihje = " — tarkista sheet_id asetuksissa"
        raise NettoVirhe(f"Google Sheets vastasi {e.code}{vihje}: {teksti}") from e
    except OSError as e:
        pankkiloki(toiminto, kohde, "katkos", "", time.time() - alku, None, str(e))
        raise _verkkovirhe(e) from e


def _sheets_alue(rivi_alku=1, rivi_loppu=None):
    loppu = f"AA{rivi_loppu}" if rivi_loppu else "AA"
    return f"{NETTO_VALILEHTI}!A{rivi_alku}:{loppu}"


def _netto_tasaa(rivit):
    """Sheets jättää tyhjät loppusolut ja -rivit pois; täytetään 27 soluun."""
    tasatut = []
    for r in rivit or []:
        r = list(r)[:NETTO_SARAKKEITA]
        r += [""] * (NETTO_SARAKKEITA - len(r))
        tasatut.append(r)
    while tasatut and all(_netto_tyhja(x) for x in tasatut[-1]):
        tasatut.pop()
    return tasatut


def lue_netto_taulukko(cfg, sheet_id):
    """Netto-välilehti kahdesti: arvot laskettuina ja kaavat sellaisinaan.

    Otsikkorivin on täsmättävä merkilleen — jos ei täsmää, taulukko ei ole
    se, jota tämä koodi luulee, eikä siihen kirjoiteta mitään."""
    import urllib.parse
    odotetut, aliakset = netto_otsikot(cfg), netto_otsikkoaliakset(cfg)
    if not sheet_id:
        raise NettoVirhe("taulukon tunnus (netto.sheet_id) puuttuu asetuksista")
    alue = urllib.parse.quote(_sheets_alue())
    arvot = _netto_tasaa(_sheets_kutsu(
        "GET", f"/{sheet_id}/values/{alue}?valueRenderOption=UNFORMATTED_VALUE"
               "&dateTimeRenderOption=FORMATTED_STRING").get("values"))
    kaavat = _netto_tasaa(_sheets_kutsu(
        "GET", f"/{sheet_id}/values/{alue}?valueRenderOption=FORMULA"
               "&dateTimeRenderOption=FORMATTED_STRING").get("values"))
    if not arvot:
        raise NettoVirhe(f"välilehti {NETTO_VALILEHTI} on tyhjä")
    otsikot = [siisti(str(x)) for x in arvot[0]]
    erot = [f"{_sarakekirjain(i)}1: odotettiin {o!r}, oli {t!r}"
            for i, (o, t) in enumerate(zip(odotetut, otsikot))
            if t != o and t not in aliakset.get(i, ())]
    if erot or len(otsikot) != NETTO_SARAKKEITA:
        raise NettoVirhe("otsikkorivi ei täsmää, keskeytetään: " + "; ".join(erot[:4]))
    # Snapshot-rivit loppuvat viimeiseen riviin, jonka Pvm on päivämäärä.
    # Niiden alla on muistiinpanoja (indeksit, linkit, oppeja), jotka eivät ole
    # rivejä tässä mielessä: niitä ei lueta, ei peilata eikä siirretä — paitsi
    # että uusi rivi työnnetään niiden edelle, ei perään.
    paivatyt = [i for i, r in enumerate(arvot[1:]) if _netto_pvm(r[0])]
    if not paivatyt:
        raise NettoVirhe("välilehdellä ei ole yhtään päivättyä riviä otsikon alla")
    loppu = paivatyt[-1] + 1
    seuraava = arvot[loppu + 1] if loppu + 1 < len(arvot) else []
    return {"arvot": arvot[1:loppu + 1], "kaavat": kaavat[1:loppu + 1],
            "otsikot": odotetut,
            "seuraava_tyhja": all(_netto_tyhja(x) for x in seuraava)}


def peilaa_netto(rivit, otsikot):
    """Koko välilehti tiedostoon data/netto.csv Rahaputken omia raportteja varten."""
    puskuri = io.StringIO()
    w = csv.writer(puskuri, delimiter=";")
    w.writerow(otsikot)
    for r in rivit:
        w.writerow([("" if _netto_tyhja(x) else
                     (f"{x:.6f}".rstrip("0").rstrip(".") if isinstance(x, float)
                      else str(x))) for x in r])
    turvakirjoita(NETTO_CSV, puskuri.getvalue())


def lue_netto_csv():
    if not NETTO_CSV.is_file():
        return []
    with open(NETTO_CSV, encoding="utf-8", newline="") as f:
        rivit = list(csv.reader(f, delimiter=";"))
    # Otsikot peilistä itsestään: ne ovat käyttäjän omat, eivät koodin.
    otsikot = rivit[0] if rivit else []
    return [dict(zip(otsikot, r)) for r in rivit[1:]]


# --- rivin valinta ja kaavat ---------------------------------------------

def _netto_vajaa(rivi):
    """Rivi, jolta puuttuu tulos: B tyhjä tai nolla, tai kaikki varat tyhjiä.
    Nolla lasketaan puuttuvaksi, koska oikea netto-omaisuus ei ole koskaan
    tasan nolla — se on kaava, jonka lähtösolut ovat vielä tyhjiä."""
    return (not _netto_luku(rivi[1])
            or all(_netto_tyhja(rivi[i]) for i in NETTO_VARAT))


def _netto_viimeinen_taysi(arvot):
    for i in range(len(arvot) - 1, -1, -1):
        if not _netto_vajaa(arvot[i]):
            return i
    return None


def netto_rivitilanne(arvot, tanaan=None):
    """Mihin riviin snapshot menee: päivitys, vajaan täydennys vai uusi.

    Rivinumerot ovat taulukon numeroita (otsikko on rivi 1)."""
    tanaan = tanaan or date.today()
    if not arvot:
        raise NettoVirhe("välilehdellä ei ole yhtään riviä otsikon alla")
    viimeinen = len(arvot) - 1
    rivinro = viimeinen + 2
    samat = [i + 2 for i, r in enumerate(arvot) if _netto_pvm(r[0]) == tanaan]
    if len(samat) > 1:
        raise NettoVirhe(f"taulukossa on jo kaksi riviä tälle päivälle "
                         f"(rivit {samat[0]} ja {samat[1]}) — selvitä käsin")
    if samat and samat[0] != rivinro:
        raise NettoVirhe(f"tämän päivän rivi {samat[0]} ei ole viimeinen rivi "
                         f"({rivinro}) — selvitä käsin")
    pvm = str(arvot[viimeinen][0])
    if samat:
        return {"tapa": "paivita", "rivinro": rivinro, "pvm": pvm}
    if _netto_vajaa(arvot[viimeinen]):
        return {"tapa": "vajaa", "rivinro": rivinro, "pvm": pvm}
    return {"tapa": "uusi", "rivinro": rivinro + 1, "pvm": pvm}


# Soluviite kaavassa: C87, $C$87, AA87. Kirjainta edeltävä kirjain sulkee
# pois funktionimet (LOG10, ATAN2), joissa on sattumalta numero.
_SOLUVIITE = re.compile(r"(?<![A-Za-z])(\$?)([A-Z]{1,3})(\$?)(\d+)")


def _siirra_kaava(kaava, vanha, uusi):
    """Kaava riviltä `vanha` riville `uusi`: vain oman rivin viitteet siirtyvät."""
    def korvaa(m):
        if int(m.group(4)) == vanha:
            return f"{m.group(1)}{m.group(2)}{m.group(3)}{uusi}"
        return m.group(0)
    return _SOLUVIITE.sub(korvaa, kaava)


def netto_laskennat(luvut):
    """Plus, Miinus, Netto, Z ja AA syötettävistä luvuista (None = tyhjä)."""
    plus = round(sum(luvut.get(i) or 0 for i in NETTO_VARAT), 2)
    miinus = round(sum(luvut.get(i) or 0 for i in NETTO_VELAT), 2)
    return {1: round(plus - miinus, 2), 23: plus, 24: miinus,
            25: round((luvut.get(3) or 0) / plus, 6) if plus else None,
            26: round(miinus / plus, 6) if plus else None}


def netto_kirjoitusrivi(luvut, pvm_teksti, kaavarivi, kaavan_rivinro, rivinro):
    """Taulukkoon kirjoitettava rivi: luvut numeroina, laskentasolut kaavoina
    jos edellinen täysi rivi käyttää kaavoja, muuten laskettuina arvoina."""
    rivi = [""] * NETTO_SARAKKEITA
    rivi[0] = pvm_teksti
    for i in NETTO_SYOTETTAVAT:
        rivi[i] = "" if luvut.get(i) is None else luvut[i]
    lasketut = netto_laskennat(luvut)
    for i in NETTO_LASKETUT:
        kaava = kaavarivi[i] if kaavarivi and i < len(kaavarivi) else None
        if isinstance(kaava, str) and kaava.startswith("="):
            rivi[i] = _siirra_kaava(kaava, kaavan_rivinro, rivinro)
        else:
            rivi[i] = "" if lasketut[i] is None else lasketut[i]
    return rivi


def _netto_valilehden_gid(sheet_id):
    """Välilehden numeerinen tunnus rivin lisäystä varten."""
    tiedot = _sheets_kutsu("GET", f"/{sheet_id}?fields=sheets.properties")
    for s in tiedot.get("sheets") or []:
        o = s.get("properties") or {}
        if o.get("title") == NETTO_VALILEHTI:
            return o.get("sheetId")
    raise NettoVirhe(f"välilehteä {NETTO_VALILEHTI} ei löydy taulukosta")


def kirjoita_netto_rivi(sheet_id, rivinro, rivi, lisaa, seuraava_tyhja=True):
    """Yksi rivi taulukkoon USER_ENTERED-tilassa: numerot numeroina, kaavat
    kaavoina, päivämäärä tekstinä jonka taulukko tulkitsee omalla
    paikallisasetuksellaan.

    Uusi rivi menee heti viimeisen päivätyn rivin alle. Jos siinä on jo
    jotain (muistiinpanot alkavat heti), väliin lisätään tyhjä rivi ensin —
    append-päätepiste veisi rivin muistiinpanojen perään, jossa se ei ole
    enää osa sarjaa."""
    import urllib.parse
    if lisaa and not seuraava_tyhja:
        gid = _netto_valilehden_gid(sheet_id)
        _sheets_kutsu("POST", f"/{sheet_id}:batchUpdate", {"requests": [{"insertDimension": {
            "range": {"sheetId": gid, "dimension": "ROWS",
                      "startIndex": rivinro - 1, "endIndex": rivinro},
            "inheritFromBefore": True}}]})
    alue = urllib.parse.quote(_sheets_alue(rivinro, rivinro))
    runko = {"range": _sheets_alue(rivinro, rivinro), "majorDimension": "ROWS",
             "values": [rivi]}
    _sheets_kutsu("PUT", f"/{sheet_id}/values/{alue}?valueInputOption=USER_ENTERED", runko)
    return rivinro


# --- lähteet -------------------------------------------------------------

def _netto_pankkisaldot(cfg):
    """Pankkihaun saldot taulukon sarakkeiksi; vain tuore ja virheetön kelpaa."""
    kartta = dict(NETTO_TILIKARTTA)
    kartta.update(_netto_cfg(cfg).get("tilit") or {})
    otsikot = netto_otsikot(cfg)
    vihjeet = dict(NETTO_VIHJESARAKKEET)
    vihjeet.update(_netto_cfg(cfg).get("vihjesarakkeet") or {})
    tilit = {siisti(str(t.get("tili", ""))).lower(): t
             for t in ((cfg.get("pankkihaku") or {}).get("tilit") or [])
             if not _on_paikanpitaja(t.get("account_id"))}
    tila = lue_pankkitila()
    tulos = {}
    for sarake, nimet in kartta.items():
        if not nimet or sarake not in otsikot:
            continue
        idx = otsikot.index(sarake)
        summa, huomiot, ok = 0.0, [], True
        for nimi in nimet:
            t = tilit.get(siisti(str(nimi)).lower())
            if not t:
                huomiot.append(f"{nimi}: ei ole pankkihaun tileissä")
                ok = False
                continue
            tt = tila.get(str(t.get("account_id", "")), {})
            if tt.get("virhekoodi") in (401, 403):
                huomiot.append(f"{nimi}: valtuutus ei kelpaa ({tt['virhekoodi']}) — "
                               "uusi pankkiyhteys ensin")
                ok = False
                continue
            saldo, haettu = tt.get("saldo"), str(tt.get("saldo_haettu", ""))[:10]
            if not isinstance(saldo, (int, float)) or not haettu:
                huomiot.append(f"{nimi}: saldoa ei ole haettu")
                ok = False
                continue
            try:
                ika = (date.today() - date.fromisoformat(haettu)).days
            except ValueError:
                ika = 10 ** 6
            if ika > NETTO_SALDO_VANHENEE_PV:
                huomiot.append(f"{nimi}: saldo on {ika} pv vanha ({haettu}) — "
                               "hae saldot uudelleen")
                ok = False
                continue
            summa += -float(saldo) if idx in NETTO_VELAT else float(saldo)
            huomiot.append(f"{nimi}: {fmt_eur(saldo)} € ({haettu})")
        if sarake in vihjeet:
            tulos[idx] = {"arvo": None, "tila": "kasin", "lahde": "pankki",
                          "huomio": "; ".join(huomiot + [vihjeet[sarake]])}
            continue
        tulos[idx] = {"arvo": round(summa, 2) if ok else None,
                      "tila": "ok" if ok else "kasin",
                      "lahde": "pankki", "huomio": "; ".join(huomiot)}
    return tulos


def netto_hae_saldot(cfg):
    """Saldot pankista snapshotia varten — vain käyttäjän pyynnöstä, koska
    jokainen haku kuluttaa pankin neljästä vuorokausihausta yhden."""
    kartta = dict(NETTO_TILIKARTTA)
    kartta.update(_netto_cfg(cfg).get("tilit") or {})
    vihjeet = dict(NETTO_VIHJESARAKKEET)
    vihjeet.update(_netto_cfg(cfg).get("vihjesarakkeet") or {})
    halutut = {siisti(str(n)).lower() for sarake, nimet in kartta.items()
               if sarake not in vihjeet for n in nimet}
    viestit = []
    for t in ((cfg.get("pankkihaku") or {}).get("tilit") or []):
        nimi, aid = str(t.get("tili", "")), str(t.get("account_id", ""))
        if _on_paikanpitaja(aid) or siisti(nimi).lower() not in halutut:
            continue
        try:
            virhe = _hae_saldo(aid, nimi)
        except (EBVirhe, OSError, ValueError) as e:
            virhe = str(e)
        viestit.append(f"{nimi}: " + (f"ei saatu — {virhe}" if virhe else "saldo haettu"))
    return viestit


def _json_kutsu(url, runko=None, otsakkeet=None, menetelma=None, aikaraja=30):
    """Pieni JSON-kutsu julkisiin rajapintoihin (Kraken, RPC, Flex)."""
    import urllib.request
    import urllib.error
    data = None
    if runko is not None:
        data = runko if isinstance(runko, bytes) else json.dumps(runko).encode()
    # Cloudflaren takana olevat julkiset RPC:t (mm. cloudflare-eth.com)
    # torjuvat Pythonin oletus-User-Agentin virheellä 1010. Esittäydytään
    # omalla nimellä.
    otsakkeet = {"User-Agent": f"Rahaputki/{VERSIO}", **(otsakkeet or {})}
    req = urllib.request.Request(url, data=data, method=menetelma, headers=otsakkeet)
    try:
        with urllib.request.urlopen(req, timeout=aikaraja, context=_ssl_konteksti()) as v:
            return v.read().decode()
    except urllib.error.HTTPError as e:
        teksti = ""
        try:
            teksti = e.read().decode()[:200]
        except OSError:
            pass
        raise NettoVirhe(f"{url.split('/')[2]} vastasi {e.code}: {teksti}") from e
    except OSError as e:
        raise _verkkovirhe(e) from e


def _kraken_symboli(omaisuus):
    """Krakenin sisäinen nimi tickerin tunnukseksi: XXBT→XBT, ZEUR→EUR,
    ETH2.S→ETH, DOT.S→DOT."""
    s = str(omaisuus).split(".")[0]
    if s == "ETH2":
        s = "ETH"
    if len(s) == 4 and s[0] in "XZ" and s not in ("XRP", "XTZ", "ZEC", "XLM", "XMR"):
        s = s[1:]
    return s


def kraken_hinta_eur(symboli):
    """Viimeisin kauppahinta euroina julkisesta tickeristä."""
    if symboli == "EUR":
        return 1.0
    vastaus = json.loads(_json_kutsu(f"{KRAKEN_API}/0/public/Ticker?pair={symboli}EUR"))
    if vastaus.get("error"):
        raise NettoVirhe(f"Kraken: {symboli}EUR — {'; '.join(vastaus['error'])}")
    for tiedot in (vastaus.get("result") or {}).values():
        return float(tiedot["c"][0])
    raise NettoVirhe(f"Kraken ei palauttanut hintaa parille {symboli}EUR")


def kraken_saldot(avain, salaisuus):
    """Balance-kutsu: nonce + POST-data tiivistetään, polku eteen, HMAC-SHA512
    base64-puretulla salaisuudella — Krakenin oma allekirjoitusmalli."""
    import base64
    import hmac
    import urllib.parse
    polku = "/0/private/Balance"
    # Nonce on avainkohtainen ja sen on aina kasvettava. Jos samaa avainta on
    # käytetty muualla nanosekuntinoncella, millisekunnit jäisivät sen alle
    # ja Kraken vastaisi "Invalid nonce" ikuisesti. Nanosekunnit ovat suurin
    # yksikkö, joka mahtuu Krakenin 64-bittiseen nonceen.
    nonce = str(time.time_ns())
    data = urllib.parse.urlencode({"nonce": nonce})
    viesti = polku.encode() + hashlib.sha256((nonce + data).encode()).digest()
    try:
        allekirjoitus = hmac.new(base64.b64decode(salaisuus), viesti, hashlib.sha512)
    except (ValueError, TypeError) as e:
        raise NettoVirhe(f"KRAKEN_API_SECRET ei ole base64-muodossa: {e}") from e
    vastaus = json.loads(_json_kutsu(
        KRAKEN_API + polku, data.encode(),
        {"API-Key": avain, "API-Sign": base64.b64encode(allekirjoitus.digest()).decode(),
         "Content-Type": "application/x-www-form-urlencoded"}))
    if vastaus.get("error"):
        raise NettoVirhe("Kraken: " + "; ".join(vastaus["error"]))
    return vastaus.get("result") or {}


def _hex_luku(teksti):
    return int(str(teksti), 16) if str(teksti).startswith("0x") else int(str(teksti))


def lompakon_saldot(lompakko):
    """Argent-lompakon saldot julkisesta JSON-RPC:stä: [(symboli, määrä)].

    Ethereum (ja muut EVM-verkot): eth_getBalance natiivitokenille ja
    balanceOf(address) ERC-20-tokeneille. Starknet: balanceOf ETH-sopimuksesta
    ja muista tokeneista, vastaus u256 (low, high)."""
    verkko = siisti(str(lompakko.get("verkko", "ethereum"))).lower()
    osoite = siisti(str(lompakko.get("osoite", "")))
    if not osoite:
        raise NettoVirhe("lompakolta puuttuu osoite")
    tokenit = lompakko.get("tokenit") or []
    saldot = []

    if verkko == "bitcoin":
        # Blockstream/mempool-tyylinen explorer: saldo = saadut − lähetetyt.
        url = (lompakko.get("rpc") or BTC_API).rstrip("/")
        tiedot = json.loads(_json_kutsu(f"{url}/address/{osoite}"))
        sat = 0
        for osa in ("chain_stats", "mempool_stats"):
            s = tiedot.get(osa) or {}
            sat += int(s.get("funded_txo_sum", 0)) - int(s.get("spent_txo_sum", 0))
        return [("XBT", sat / 10 ** 8)]

    def rpc(method, params, url):
        v = json.loads(_json_kutsu(url, {"jsonrpc": "2.0", "id": 1, "method": method,
                                         "params": params},
                                   {"Content-Type": "application/json"}))
        if v.get("error"):
            raise NettoVirhe(f"{verkko}: {v['error'].get('message', v['error'])}")
        return v.get("result")

    if verkko == "starknet":
        url = lompakko.get("rpc") or STARKNET_RPC
        kohteet = [{"symboli": "ETH", "sopimus": STARKNET_ETH, "desimaalit": 18}] + tokenit
        for t in kohteet:
            tulos = rpc("starknet_call", {
                "request": {"contract_address": t["sopimus"],
                            "entry_point_selector": STARKNET_BALANCEOF,
                            "calldata": [osoite]},
                "block_id": "latest"}, url)
            raaka = _hex_luku(tulos[0]) + (_hex_luku(tulos[1]) << 128 if len(tulos) > 1 else 0)
            saldot.append((t["symboli"], raaka / 10 ** int(t.get("desimaalit", 18))))
        return saldot
    url = lompakko.get("rpc") or (ZKSYNC_RPC if verkko == "zksync" else ETH_RPC)
    wei = _hex_luku(rpc("eth_getBalance", [osoite, "latest"], url))
    saldot.append((siisti(str(lompakko.get("symboli", "ETH"))) or "ETH", wei / 10 ** 18))
    for t in tokenit:
        data = "0x70a08231" + osoite.lower().replace("0x", "").rjust(64, "0")
        tulos = rpc("eth_call", [{"to": t["sopimus"], "data": data}, "latest"], url)
        maara = _hex_luku(tulos) / 10 ** int(t.get("desimaalit", 18))
        if str(t.get("symboli", "")).upper() == "WSTETH" and maara:
            suhde = rpc("eth_call", [{"to": t["sopimus"], "data": WSTETH_STETH_PER_TOKEN},
                                     "latest"], url)
            saldot.append(("ETH", maara * _hex_luku(suhde) / 10 ** 18,
                           f"{maara:g} wstETH"))
            continue
        saldot.append((t["symboli"], maara))
    return saldot


def netto_krypto(cfg):
    """Sarake E: Kraken-tili + Argent-lompakot euroina. Palauttaa kentän
    samassa muodossa kuin pankkisaldot."""
    env = _netto_env()
    lompakot = _netto_cfg(cfg).get("lompakot") or []
    if not (env["KRAKEN_API_KEY"] and env["KRAKEN_API_SECRET"]) and not lompakot:
        return {"arvo": None, "tila": "kasin", "lahde": "krypto",
                "huomio": "Kraken-avaimia (asetukset/netto.env) tai lompakoita "
                          "(netto.lompakot) ei ole asetettu"}
    yhteensa, erittely, puutteet, hinnat = 0.0, [], [], {}

    def eurona(symboli, maara, nimi, selite=""):
        nonlocal yhteensa
        if abs(maara) < 1e-9:
            return
        if selite:
            nimi = f"{nimi} {selite} ≈"
        try:
            if symboli not in hinnat:
                hinnat[symboli] = kraken_hinta_eur(symboli)
        except (NettoVirhe, OSError, ValueError, KeyError) as e:
            puutteet.append(f"{nimi} {symboli}: ei hintaa ({e})")
            return
        eur = round(maara * hinnat[symboli], 2)
        yhteensa += eur
        erittely.append(f"{nimi} {maara:g} {symboli} = {fmt_eur(eur)} €")

    if env["KRAKEN_API_KEY"] and env["KRAKEN_API_SECRET"]:
        try:
            for omaisuus, maara in kraken_saldot(env["KRAKEN_API_KEY"],
                                                 env["KRAKEN_API_SECRET"]).items():
                eurona(_kraken_symboli(omaisuus), float(maara), "Kraken")
        except (NettoVirhe, OSError, ValueError) as e:
            puutteet.append(f"Kraken: {e}")
    for lompakko in lompakot:
        nimi = siisti(str(lompakko.get("nimi", ""))) or "lompakko"
        if not siisti(str(lompakko.get("osoite", ""))):
            # Paikanpitäjä ilman osoitetta ei ole virhe: se on muistutus, ja
            # muut lähteet kelpaavat silti.
            erittely.append(f"{nimi}: osoite puuttuu asetuksista, ohitettu")
            continue
        try:
            for saldo in lompakon_saldot(lompakko):
                eurona(saldo[0], saldo[1], nimi, saldo[2] if len(saldo) > 2 else "")
        except (NettoVirhe, OSError, ValueError, KeyError, IndexError, TypeError) as e:
            puutteet.append(f"{nimi}: {e}")
    ok = not puutteet
    return {"arvo": round(yhteensa, 2) if (erittely and ok) else None,
            "tila": "ok" if ok else "kasin", "lahde": "krypto",
            "huomio": "; ".join(erittely + puutteet) or "ei saldoja"}


def ibkr_flex_nav(token, kysely, perusosoite=None):
    """Salkun arvo IBKR:n Flex Web Servicestä: ensin pyyntö, sitten raportin
    nouto viitekoodilla. Raportti valmistuu sekunneissa, joten noutoa
    yritetään muutaman kerran. Kysely on tehtävä XML-muotoon ja siinä on
    oltava Net Asset Value- tai Equity Summary -osio."""
    import xml.etree.ElementTree as ET
    import urllib.parse
    perus = perusosoite or IBKR_FLEX
    q = urllib.parse.urlencode({"t": token, "q": kysely, "v": "3"})
    vastaus = ET.fromstring(_json_kutsu(f"{perus}/SendRequest?{q}"))
    if (vastaus.findtext("Status") or "").lower() != "success":
        raise NettoVirhe(f"IBKR Flex: {vastaus.findtext('ErrorCode')} "
                         f"{vastaus.findtext('ErrorMessage')}")
    viite = vastaus.findtext("ReferenceCode")
    osoite = vastaus.findtext("Url") or f"{perus}/GetStatement"
    raportti = None
    for yritys in range(8):
        q2 = urllib.parse.urlencode({"t": token, "q": viite, "v": "3"})
        teksti = _json_kutsu(f"{osoite}?{q2}")
        juuri = ET.fromstring(teksti)
        if juuri.tag == "FlexStatementResponse":
            koodi = juuri.findtext("ErrorCode") or ""
            # 1019 = raportti on vielä generoitavana
            if koodi in ("1019", "1021") and yritys < 7:
                time.sleep(2 + yritys)
                continue
            raise NettoVirhe(f"IBKR Flex: {koodi} {juuri.findtext('ErrorMessage')}")
        raportti = juuri
        break
    if raportti is None:
        raise NettoVirhe("IBKR Flex: raportti ei valmistunut")
    # Osio listaa arvon raporttipäivittäin, yhden päivän jaksollakin kaksi
    # riviä: edellisen pankkipäivän päätös ja jakson päätös. Jos kyselyssä
    # ei ole Report Date -kenttää, rivit ovat ilman päivää mutta
    # aikajärjestyksessä — silloin viimeinen on tuorein.
    paras = None
    for e in raportti.iter("EquitySummaryByReportDateInBase"):
        pvm, arvo = e.get("reportDate", ""), e.get("total")
        if arvo and (paras is None or pvm >= paras[0]):
            paras = (pvm, float(arvo), e.get("currency", ""))
    if paras is None:
        for e in raportti.iter("ChangeInNAV"):
            if e.get("endingValue"):
                paras = (e.get("toDate", ""), float(e["endingValue"]), e.get("currency", ""))
    if paras is None:
        raise NettoVirhe("IBKR Flex: kyselyssä ei ole Net Asset Value- tai "
                         "Equity Summary in Base -osiota")
    return {"arvo": round(paras[1], 2), "pvm": paras[0], "valuutta": paras[2]}


def netto_lynx(cfg):
    """Sarake I: välittäjän salkku IBKR:n Flex-rajapinnasta (LYNX käyttää
    IBKR:n alustaa), jos tunnukset on."""
    env = _netto_env()
    if not (env["IBKR_FLEX_TOKEN"] and env["IBKR_FLEX_QUERY_ID"]):
        return {"arvo": None, "tila": "kasin", "lahde": "ibkr",
                "huomio": "IBKR_FLEX_TOKEN / IBKR_FLEX_QUERY_ID ei ole asetettu "
                          "(asetukset/netto.env)"}
    try:
        nav = ibkr_flex_nav(env["IBKR_FLEX_TOKEN"], env["IBKR_FLEX_QUERY_ID"],
                            _netto_cfg(cfg).get("ibkr_flex_url"))
    except (NettoVirhe, OSError, ValueError) as e:
        return {"arvo": None, "tila": "kasin", "lahde": "ibkr", "huomio": f"IBKR Flex: {e}"}
    huomio = f"NAV {nav['pvm']} {nav['valuutta']}".strip()
    if nav["valuutta"] and nav["valuutta"] != "EUR":
        return {"arvo": None, "tila": "kasin", "lahde": "ibkr",
                "huomio": huomio + " — perusvaluutta ei ole euro, syötä käsin"}
    return {"arvo": nav["arvo"], "tila": "ok", "lahde": "ibkr", "huomio": huomio}


def netto_lainat(cfg, sheet_id):
    """Velkasarakkeet Lainat-välilehdeltä: luku otsikkosolun alta. Palauttaa
    kentät samassa muodossa kuin pankkisaldot; virhe on huomio, ei keskeytys."""
    import urllib.parse
    asetus = dict(NETTO_LAINAT)
    asetus.update(_netto_cfg(cfg).get("lainat") or {})
    sarakkeet = asetus.get("sarakkeet") or {}
    otsikot = netto_otsikot(cfg)
    kohteet = {s: otsikot.index(s) for s in sarakkeet if s in otsikot}
    if not kohteet or not asetus.get("valilehti"):
        return {}
    tulos = {}
    try:
        alue = urllib.parse.quote(f"{asetus['valilehti']}!A1:Z30")
        rivit = _netto_tasaa(_sheets_kutsu(
            "GET", f"/{sheet_id}/values/{alue}?valueRenderOption=UNFORMATTED_VALUE"
                   "&dateTimeRenderOption=FORMATTED_STRING").get("values"))
    except (NettoVirhe, OSError, ValueError) as e:
        for s, idx in kohteet.items():
            tulos[idx] = {"arvo": None, "tila": "kasin", "lahde": "lainat",
                          "huomio": f"{asetus['valilehti']}-välilehteä ei saatu: {e}"}
        return tulos

    def etsi(teksti):
        haku = siisti(str(teksti)).lower()
        for r, rivi in enumerate(rivit):
            for c, solu in enumerate(rivi):
                if siisti(str(solu)).lower() == haku:
                    return r, c
        return None

    paivitetty = ""
    osuma = etsi(asetus.get("paivitetty", ""))
    if osuma and osuma[1] + 1 < len(rivit[osuma[0]]):
        paivitetty = str(rivit[osuma[0]][osuma[1] + 1])
    for sarake, idx in kohteet.items():
        osuma = etsi(sarakkeet[sarake])
        arvo = None
        if osuma and osuma[0] + 1 < len(rivit):
            arvo = _netto_luku(rivit[osuma[0] + 1][osuma[1]])
        if osuma is None:
            huomio = f"otsikkoa {sarakkeet[sarake]!r} ei löydy välilehdeltä {asetus['valilehti']}"
        elif arvo is None:
            huomio = f"{asetus['valilehti']}!{_sarakekirjain(osuma[1])}{osuma[0] + 2} on tyhjä"
        else:
            huomio = (f"{asetus['valilehti']}!{_sarakekirjain(osuma[1])}{osuma[0] + 2}"
                      + (f", tilanne päivitetty {paivitetty}" if paivitetty else "")
                      + ("; negatiivinen = nettosaatava" if arvo < 0 else ""))
        tulos[idx] = {"arvo": arvo, "tila": "ok" if arvo is not None else "kasin",
                      "lahde": "lainat", "huomio": huomio}
    return tulos


def _tarkka_luku(arvo):
    """Osuusmäärä tai rahaston arvo ilman pyöristystä: neljä desimaalia on
    merkitsevää, ja parsi_summa pyöristää sentteihin."""
    if arvo is None or isinstance(arvo, bool):
        return None
    if isinstance(arvo, (int, float)):
        return float(arvo)
    s = str(arvo).replace("\u00a0", " ").replace(" ", "").strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def seligson_arvo(rahasto):
    """Rahaston tuorein päiväarvo ja sen päivä Seligsonin CSV-historiasta.
    Tiedosto on vanhimmasta uusimpaan, joten luetaan lopusta."""
    tunnus = re.sub(r"[^a-z0-9-]", "", str(rahasto).lower())
    if not tunnus:
        raise NettoVirhe(f"rahaston tunnus {rahasto!r} ei kelpaa")
    teksti = _json_kutsu(f"{SELIGSON_ARVOT}/{tunnus}_exc.csv")
    for rivi in reversed(teksti.splitlines()):
        rivi = rivi.strip()
        if not rivi:
            continue
        pvm_teksti, _, arvo_teksti = rivi.partition(";")
        pvm, arvo = _netto_pvm(pvm_teksti), _tarkka_luku(arvo_teksti)
        if pvm is None or arvo is None:
            raise NettoVirhe(f"Seligson {tunnus}: odottamaton rivi {rivi!r}")
        return pvm, arvo
    raise NettoVirhe(f"Seligson {tunnus}: arvotiedosto on tyhjä")


def _fmt_osuudet(x):
    """1234.5 -> '1 234,5'; 16.905 -> '16,905' (neljä desimaalia, nollat pois)."""
    return f"{x:,.4f}".replace(",", " ").replace(".", ",").rstrip("0").rstrip(",")


def netto_seligson(cfg):
    """Seligson-sarakkeet: osuudet asetuksista × rahaston julkinen päiväarvo.
    Tila on 'osittain', koska osuusmäärä on käsin ylläpidetty: se vanhenee
    hiljaa, jos ostaa tai myy eikä päivitä asetuksia. Erittely näytetään,
    jotta sen huomaa."""
    asetus = _netto_cfg(cfg).get("seligson") or {}
    otsikot = netto_otsikot(cfg)
    tulos = {}
    for sarake, rahastot in asetus.items():
        if sarake not in otsikot:
            raise NettoVirhe(f"netto.seligson: saraketta {sarake!r} ei ole taulukossa")
        if not rahastot:
            continue
        idx = otsikot.index(sarake)
        summa, osat, ongelmat, vanhin = 0.0, [], [], None
        for r in rahastot:
            r = r if isinstance(r, dict) else {}
            tunnus = r.get("rahasto")
            nimi = r.get("nimi") or tunnus or "?"
            osuudet = _tarkka_luku(r.get("osuudet"))
            if not tunnus or osuudet is None:
                ongelmat.append(f"{nimi}: rahasto tai osuudet puuttuu asetuksista")
                continue
            try:
                pvm, arvo = seligson_arvo(tunnus)
            except (NettoVirhe, OSError, ValueError) as e:
                ongelmat.append(f"{nimi}: {e}")
                continue
            summa += osuudet * arvo
            vanhin = pvm if vanhin is None or pvm < vanhin else vanhin
            osat.append(f"{nimi} {_fmt_osuudet(osuudet)} os × {_fmt_osuudet(arvo)} € "
                        f"= {fmt_eur(osuudet * arvo)} € ({_netto_pvm_teksti(pvm)})")
        if ongelmat:
            # Osasumma olisi väärä luku oikean näköisenä: koko sarake jää käsin.
            tulos[idx] = {"arvo": None, "tila": "kasin", "lahde": "seligson",
                          "huomio": "; ".join(ongelmat + osat)}
            continue
        huomio = "osuudet asetuksista (netto.seligson); " + "; ".join(osat)
        if vanhin and (date.today() - vanhin).days > NETTO_RAHASTOARVO_VANHENEE_PV:
            huomio += f"; arvo on {(date.today() - vanhin).days} pv vanha"
        tulos[idx] = {"arvo": round(summa, 2), "tila": "osittain", "lahde": "seligson",
                      "huomio": huomio}
    return tulos


# --- esitäyttö ja kirjoitus ----------------------------------------------

def netto_esitaytto(cfg, sheet_id, lahteet=True):
    """Kaikki mitä lomake tai komentorivi tarvitsee: taulukon tila, edellisen
    täyden rivin arvot oletuksina ja rajapinnoista haetut päälle."""
    taulukko = lue_netto_taulukko(cfg, sheet_id)
    arvot, kaavat, otsikot = taulukko["arvot"], taulukko["kaavat"], taulukko["otsikot"]
    peilaa_netto(arvot, otsikot)
    tilanne = netto_rivitilanne(arvot)
    i_taysi = _netto_viimeinen_taysi(arvot)
    if i_taysi is None:
        raise NettoVirhe("taulukossa ei ole yhtään täyttä riviä, josta ottaa oletukset")
    edellinen = arvot[i_taysi]
    kaavarivi = kaavat[i_taysi] if i_taysi < len(kaavat) else None
    kentat = {}
    for i in NETTO_SYOTETTAVAT:
        ed = _netto_luku(edellinen[i])
        kentat[i] = {"sarake": _sarakekirjain(i), "otsikko": otsikot[i],
                     "arvo": ed, "edellinen": ed, "tila": "kasin",
                     "lahde": "edellinen rivi", "huomio": ""}
    vajaa = {}
    if tilanne["tapa"] == "vajaa":
        # Vajaalle riville jo kirjoitetut luvut ovat tuoreempia kuin edellisen
        # täyden rivin: ne ovat se, mitä käyttäjä ehti täyttää.
        vajaa = {i: _netto_luku(arvot[-1][i]) for i in NETTO_SYOTETTAVAT
                 if _netto_luku(arvot[-1][i]) is not None}
        for i, v in vajaa.items():
            kentat[i].update(arvo=v, lahde=f"vajaa rivi {arvot[-1][0]}")
    if lahteet:
        haetut = _netto_pankkisaldot(cfg)
        haetut[4] = netto_krypto(cfg)
        haetut[8] = netto_lynx(cfg)
        haetut.update(netto_lainat(cfg, sheet_id))
        haetut.update(netto_seligson(cfg))
        for i, h in haetut.items():
            if h["arvo"] is not None:
                kentat[i].update(arvo=h["arvo"], lahde=h["lahde"], tila=h["tila"],
                                 huomio=h["huomio"])
            else:
                # Lähde ei antanut lukua: oletus jää, mutta syy näytetään.
                kentat[i].update(tila="kasin", huomio=h["huomio"])
    kaavoja = bool(kaavarivi) and any(isinstance(kaavarivi[i], str)
                                      and kaavarivi[i].startswith("=")
                                      for i in NETTO_LASKETUT)
    return {"pvm": _netto_pvm_teksti(date.today()), "tilanne": tilanne,
            "kentat": kentat, "edellinen_pvm": str(edellinen[0]),
            "edellinen_rivinro": i_taysi + 2, "kaavoja": kaavoja,
            "vajaa_arvot": vajaa, "rivit": len(arvot),
            "viimeinen_pvm": str(arvot[-1][0]),
            "ensimmainen": not NETTO_CSV.exists()}


def netto_kirjoita(cfg, sheet_id, luvut, tapa, nahty_rivit, nahty_viimeinen_pvm):
    """Rivi taulukkoon. Taulukko luetaan uudelleen juuri ennen kirjoitusta:
    jos se on muuttunut sen jälkeen kun rivi näytettiin, keskeytetään."""
    taulukko = lue_netto_taulukko(cfg, sheet_id)
    arvot, kaavat = taulukko["arvot"], taulukko["kaavat"]
    if len(arvot) != int(nahty_rivit) or str(arvot[-1][0]) != str(nahty_viimeinen_pvm):
        raise NettoVirhe("taulukko on muuttunut sen jälkeen kun rivi näytettiin — "
                         "lataa esitäyttö uudelleen")
    tilanne = netto_rivitilanne(arvot)
    if tapa == "paivita" and tilanne["tapa"] != "paivita":
        raise NettoVirhe("tälle päivälle ei ole riviä päivitettäväksi")
    if tapa == "taydenna" and tilanne["tapa"] != "vajaa":
        raise NettoVirhe("viimeinen rivi ei ole vajaa — täydennettävää ei ole")
    if tapa == "uusi" and tilanne["tapa"] == "paivita":
        raise NettoVirhe(f"tälle päivälle on jo rivi {tilanne['rivinro']} — "
                         "päivitä se, älä lisää toista")
    if tapa not in ("uusi", "paivita", "taydenna"):
        raise NettoVirhe(f"tuntematon rivivalinta {tapa!r}")
    rivinro = len(arvot) + 2 if tapa == "uusi" else tilanne["rivinro"]
    i_taysi = _netto_viimeinen_taysi(arvot)
    kaavarivi = kaavat[i_taysi] if i_taysi is not None and i_taysi < len(kaavat) else None
    rivi = netto_kirjoitusrivi(luvut, _netto_pvm_teksti(date.today()), kaavarivi,
                               (i_taysi or 0) + 2, rivinro)
    if tapa != "uusi":
        # Samalle riville kirjoitettaessa käyttäjän omat erittelykaavat
        # ("=12000+999+350") säilyvät, jos luku ei muuttunut: kaava on hänen
        # muistiinpanonsa siitä, mistä summa koostuu.
        vanha_kaava = kaavat[rivinro - 2] if rivinro - 2 < len(kaavat) else []
        vanha_arvo = arvot[rivinro - 2]
        for i in NETTO_SYOTETTAVAT:
            k = vanha_kaava[i] if i < len(vanha_kaava) else None
            if (isinstance(k, str) and k.startswith("=") and luvut.get(i) is not None
                    and _netto_luku(vanha_arvo[i]) is not None
                    and abs(_netto_luku(vanha_arvo[i]) - luvut[i]) < 0.005):
                rivi[i] = k
    kirjoitettu = kirjoita_netto_rivi(sheet_id, rivinro, rivi, lisaa=(tapa == "uusi"),
                                      seuraava_tyhja=taulukko["seuraava_tyhja"])
    uusi = lue_netto_taulukko(cfg, sheet_id)
    peilaa_netto(uusi["arvot"], uusi["otsikot"])
    tulos = uusi["arvot"][kirjoitettu - 2] if kirjoitettu - 2 < len(uusi["arvot"]) else None
    if not tulos or _netto_pvm(tulos[0]) != date.today():
        raise NettoVirhe(f"rivi {kirjoitettu} kirjoitettiin, mutta sen päivämäärä ei "
                         "luettaessa ole tämä päivä — tarkista taulukko käsin")
    return {"rivinro": kirjoitettu, "rivi": tulos,
            "netto": _netto_luku(tulos[1]), "plus": _netto_luku(tulos[23]),
            "miinus": _netto_luku(tulos[24])}


def _netto_sheet_id(cfg, testi=False):
    nk = _netto_cfg(cfg)
    return siisti(str(nk.get("sheet_id_testi" if testi else "sheet_id") or ""))


def netto_valmius(cfg, testi=False):
    """Mikä käyttöönotosta puuttuu; tyhjä lista = valmis."""
    puutteet = []
    if not _netto_sheet_id(cfg, testi):
        puutteet.append("taulukon tunnus asetuksissa: netto.sheet_id"
                        + ("_testi" if testi else "") + " (asetukset/config.json)")
    if not PALVELUTILI.is_file():
        puutteet.append(f"palvelutilin avain: {PALVELUTILI}")
    try:
        import jwt  # noqa: F401
        import cryptography  # noqa: F401
    except ImportError:
        puutteet.append("kirjastot pyjwt ja cryptography (samat kuin pankkihaussa)")
    return puutteet


def _netto_tulosta(e):
    """Esitäytön rivi konsoliin: sarake, arvo, mistä se tuli."""
    luvut = {i: k["arvo"] for i, k in e["kentat"].items()}
    lask = netto_laskennat(luvut)
    print(f"\nNetto-snapshot {e['pvm']} — oletukset riviltä {e['edellinen_rivinro']} "
          f"({e['edellinen_pvm']})")
    for i in NETTO_SYOTETTAVAT:
        k = e["kentat"][i]
        arvo = "—" if k["arvo"] is None else fmt_eur(k["arvo"])
        merkki = {"ok": "✓", "osittain": "~", "kasin": "✎"}.get(k["tila"], " ")
        lisa = f"  ({k['huomio']})" if k["huomio"] else ""
        print(f"  {merkki} {k['sarake']:>2} {k['otsikko']:<34} {arvo:>14}  "
              f"[{k['lahde']}]{lisa}")
    print(f"     X  Plus                               {fmt_eur(lask[23]):>14}")
    print(f"     Y  Miinus                             {fmt_eur(lask[24]):>14}")
    print(f"     B  Netto-omaisuus                     {fmt_eur(lask[1]):>14}")
    if lask[25] is not None:
        print(f"     Z  Asunto/autopaikka omaisuudesta    {fmt_eur(lask[25] * 100):>13} %")
        print(f"    AA  Net gearing                        {fmt_eur(lask[26] * 100):>13} %")
    print("  ✓ haettu rajapinnasta   ~ osittain   ✎ käsin (oletuksena edellinen rivi)")
    print("  Laskentasolut: " + ("kaavat toistetaan edelliseltä riviltä"
                                 if e["kaavoja"] else "arvot lasketaan tässä"))
    t = e["tilanne"]
    if t["tapa"] == "paivita":
        print(f"  Rivi: viimeinen rivi {t['rivinro']} on jo tältä päivältä → päivitetään se")
    elif t["tapa"] == "vajaa":
        print(f"  Rivi: viimeinen rivi {t['rivinro']} ({t['pvm']}) on vajaa → "
              "täydennetään se tai lisätään uusi")
        if e["vajaa_arvot"]:
            print("        vajaalla rivillä jo: " + ", ".join(
                f"{e['kentat'][i]['otsikko']} {fmt_eur(v)}" for i, v in e["vajaa_arvot"].items()))
    else:
        print(f"  Rivi: lisätään uusi rivi {t['rivinro']} (edellinen {t['pvm']})")


def cmd_netto(args):
    cfg = lue_config()
    testi = getattr(args, "testi", False)
    puutteet = netto_valmius(cfg, testi)
    if puutteet:
        print("Netto-snapshotia ei ole otettu käyttöön. Puuttuu:")
        for p in puutteet:
            print(f"  · {p}")
        print("Ohje: koodi/OHJE.md, luku Netto-omaisuus.")
        return
    sheet_id = _netto_sheet_id(cfg, testi)
    if testi:
        print("Testitaulukko (netto.sheet_id_testi).")
    if getattr(args, "saldot", False):
        print("Haetaan saldot pankista (kuluttaa pankkihakuja):")
        for v in netto_hae_saldot(cfg):
            print(f"  · {v}")
    try:
        e = netto_esitaytto(cfg, sheet_id)
    except (NettoVirhe, OSError, ValueError) as err:
        print(f"⚠ Keskeytetty ennen kirjoitusta: {err}")
        sys.exit(1)
    for asetus in getattr(args, "aseta", None) or []:
        nimi, _, arvo = str(asetus).partition("=")
        osumat = [i for i in NETTO_SYOTETTAVAT
                  if e["kentat"][i]["otsikko"].lower().startswith(siisti(nimi).lower())
                  or _sarakekirjain(i) == siisti(nimi).upper()]
        if len(osumat) != 1:
            print(f"⚠ --aseta {asetus!r}: sarake ei ole yksiselitteinen")
            sys.exit(1)
        e["kentat"][osumat[0]].update(arvo=_netto_luku(arvo), lahde="komentorivi",
                                      tila="ok", huomio="")
    _netto_tulosta(e)
    print(f"  Peili: data/{NETTO_CSV.name} ({e['rivit']} riviä)")
    if getattr(args, "kuiva", False):
        print("\nKuiva ajo — taulukkoon ei kirjoitettu mitään.")
        return
    if e["ensimmainen"]:
        print("\nEnsimmäinen ajo on aina kuiva: rivi näytettiin, mutta sitä ei "
              "kirjoitettu. Aja uudelleen, niin kirjoitus kysytään.")
        return
    if not sys.stdin.isatty():
        print("\nKirjoitus vaatii vahvistuksen päätteessä — ei kirjoitettu.")
        return
    t = e["tilanne"]
    tapa = {"paivita": "paivita", "uusi": "uusi"}.get(t["tapa"])
    if t["tapa"] == "vajaa":
        tapa = _valikko(f"Viimeinen rivi {t['rivinro']} ({t['pvm']}) on vajaa.",
                        [("taydenna", f"Täydennä rivi {t['rivinro']} tämän päivän luvuilla "
                                      f"(päivämääräksi tulee {e['pvm']})"),
                         ("uusi", f"Lisää uusi rivi {t['rivinro'] + 1}")], oletus=1)
    rivinro = t["rivinro"] if tapa != "uusi" or t["tapa"] == "uusi" else t["rivinro"] + 1
    kasin = [k["otsikko"] for i, k in e["kentat"].items()
             if k["tila"] == "kasin" and k["lahde"] != "komentorivi"]
    if kasin:
        print(f"\nKäsin täytettävät sarakkeet saavat edellisen rivin arvon: {', '.join(kasin)}")
        print("  (muuta: --aseta \"Rahastot Seligson=1234,56\" tai käytä selaimen lomaketta)")
    if not _kylla(f"\nKirjoitetaanko rivi {rivinro} taulukkoon?", oletus=False):
        print("Ei kirjoitettu.")
        return
    try:
        tulos = netto_kirjoita(cfg, sheet_id, {i: k["arvo"] for i, k in e["kentat"].items()},
                               tapa, e["rivit"], e["viimeinen_pvm"])
    except (NettoVirhe, OSError, ValueError) as err:
        print(f"⚠ Kirjoitus epäonnistui: {err}")
        sys.exit(1)
    netto = tulos["netto"]
    print(f"✓ Rivi {tulos['rivinro']} kirjoitettu — netto-omaisuus "
          f"{fmt_eur(netto) if netto is not None else '?'} €. Peili päivitetty.")


def netto_osio_html(cfg):
    """Raportin Netto-omaisuus-osio: edellinen snapshot ja historiataulukko
    paikallisesta peilistä. Nappi vie lomakkeelle; ilman peiliä vain nappi."""
    rivit = lue_netto_csv()
    nappi = ('<a href="netto" class="nettonappi" id="nappi-netto" hidden>'
             'Netto-snapshot</a>')
    if not rivit:
        return ""
    taydet = [r for r in rivit if (r.get("Netto-omaisuus") or "").strip()]
    viimeisin = taydet[-1]["Pvm"] if taydet else "—"

    def luku(r, nimi, prosentti=False):
        try:
            x = float(r.get(nimi) or "")
        except ValueError:
            return "—"
        return f"{fmt_eur(x * 100)} %" if prosentti else fmt_eur(x)

    taulu = "".join(
        f'<tr><td>{html.escape(r["Pvm"])}</td>'
        f'<td class="num">{luku(r, "Netto-omaisuus")}</td>'
        f'<td class="num">{luku(r, "Plus")}</td>'
        f'<td class="num">{luku(r, "Miinus")}</td>'
        f'<td class="num">{luku(r, "Net gearing = nettovelkaantumisaste", True)}</td></tr>'
        for r in reversed(rivit[-12:]))
    return (f'<h2>Netto-omaisuus <span class="pikkuteksti">— edellinen snapshot '
            f'{html.escape(viimeisin)}</span></h2>\n'
            f'<p>{nappi}</p>'
            f'<div style="overflow-x:auto"><table><tr><th>Pvm</th>'
            f'<th class="num">Netto</th><th class="num">Varat</th>'
            f'<th class="num">Velat</th><th class="num">Net gearing</th></tr>'
            f'{taulu}</table></div>\n'
            f'<p class="pikkuteksti">Peili Google Sheets -taulukon Netto-välilehdestä '
            f'(data/{NETTO_CSV.name}, {len(rivit)} riviä). Snapshot otetaan harvakseltaan '
            f'napista; se näyttää rivin ennen kuin kirjoittaa sen.</p>')


NETTO_SIVU = r"""<!doctype html>
<html lang="fi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Rahaputki — netto-snapshot</title>
<style>
:root { --muste:#26241f; --paperi:#f7f5f0; --vaalea:#eae6dd; --raja:#c9c3b8;
        --hyva:#2e7d5b; --huono:#b3502d; }
* { box-sizing:border-box }
body { font:15px/1.5 "Iowan Old Style","Palatino Linotype",Georgia,serif;
       color:var(--muste); background:var(--paperi); margin:0; padding:1.5rem 1rem 5rem }
main { max-width:1040px; margin:0 auto }
h1 { font-size:1.45rem; margin:0 0 .2rem }
h2 { font-size:1.05rem; margin:1.4rem 0 .4rem }
.johdanto { color:#6b665c; margin:0 0 1rem; max-width:70ch }
.paneeli { background:#fff; border:1px solid var(--raja); border-radius:10px;
           padding:1.2rem 1.4rem; margin:0 0 1rem }
table { width:100%; border-collapse:collapse }
th, td { text-align:left; padding:.3rem .5rem .3rem 0; border-bottom:1px solid var(--vaalea);
         vertical-align:top }
th { font-weight:normal; color:#6b665c; font-size:.85em }
td.num, th.num { text-align:right; white-space:nowrap }
td.sar { color:#8a8578; font:12px ui-monospace,Menlo,Consolas,monospace; width:2.2rem }
input.luku { font:inherit; width:9.5rem; text-align:right; padding:.3rem .5rem;
             border:1px solid var(--raja); border-radius:6px; background:#fff }
input.luku.haettu { background:#eef5f0 }
input.luku.osittain { background:#f6efdc }
.lahde { font-size:.82em; color:#6b665c; max-width:40ch }
.merkki { display:inline-block; width:1.1em }
.ok .merkki { color:var(--hyva) } .osittain .merkki { color:#a37a1c } .kasin .merkki { color:#8a8578 }
tr.velka td.sar { color:var(--huono) }
tr.lask td { color:#6b665c } tr.lask td.num { font-weight:bold; color:var(--muste) }
button { font:inherit; padding:.4rem .9rem; border:1px solid var(--raja); border-radius:6px;
         background:#fff; cursor:pointer }
button:hover:enabled { background:var(--vaalea) }
button:disabled { opacity:.45; cursor:not-allowed }
button.paa { background:var(--muste); color:var(--paperi); border-color:var(--muste) }
button.paa:hover:enabled { background:#3d3a33 }
.rivi { display:flex; gap:.6rem; align-items:center; flex-wrap:wrap; margin:.8rem 0 0 }
.viesti, .virhe, .varo { padding:.6rem .8rem; border-radius:6px; margin:0 0 1rem }
.viesti { background:#e6f0e9; border:1px solid #b7d4c3 }
.varo { background:#f3e3c8; border:1px solid #ddc79a }
.virhe { background:#f6e3dc; border:1px solid #dcae98 }
.pikku { font-size:.85em; color:#6b665c }
a.paluu { color:#6b665c; font-size:.9em }
label.valinta { display:block; margin:.3rem 0 }
@media (max-width:720px) { input.luku { width:7.5rem } .lahde { max-width:none } }
</style></head><body><main>
<h1>Netto-snapshot</h1>
<p class="johdanto">Yksi rivi Google Sheets -taulukon Netto-välilehdelle. Haetut arvot
on esitäytetty, käsin täytettävät saavat oletuksena edellisen rivin arvon. Mitään ei
kirjoiteta ennen kuin painat <em>Kirjoita taulukkoon</em>.
<a class="paluu" href="/">← raporttiin</a></p>
<div id="tila" class="pikku">Luetaan taulukkoa ja lähteitä…</div>
<div id="sisalto"></div>
<script>
var T = null, kesken = false;
function h(s){ var d=document.createElement('div'); d.textContent=String(s==null?'':s); return d.innerHTML; }
function el(id){ return document.getElementById(id); }
function eur(n){ if(n===null||n===undefined||isNaN(n)) return '—';
  var s=Math.abs(n).toFixed(2).replace('.',','); s=s.replace(/\B(?=(\d{3})+(?!\d))/g,' ');
  return (n<0?'−':'')+s; }
function luku(s){ s=String(s||'').replace(/−/g,'-').replace(/[\s €]/g,'').replace(',','.');
  if(!s) return null; var x=parseFloat(s); return isNaN(x)?null:Math.round(x*100)/100; }
function api(data){
  return fetch('api/netto',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(data)}).then(function(r){return r.json();});
}
function lue(){
  var luvut={};
  document.querySelectorAll('input.luku').forEach(function(i){ luvut[i.dataset.idx]=luku(i.value); });
  return luvut;
}
function laske(){
  var l=lue(), plus=0, miinus=0;
  for(var i=2;i<=10;i++) plus+=(l[i]||0);
  for(var j=11;j<=22;j++) miinus+=(l[j]||0);
  el('l-plus').textContent=eur(plus); el('l-miinus').textContent=eur(miinus);
  el('l-netto').textContent=eur(plus-miinus);
  el('l-z').textContent=plus?((l[3]||0)/plus*100).toFixed(2).replace('.',',')+' %':'—';
  el('l-aa').textContent=plus?(miinus/plus*100).toFixed(2).replace('.',',')+' %':'—';
}
function piirra(){
  var s=el('sisalto'), out='';
  if(!T){ s.innerHTML=''; return; }
  if(T.virhe) out+='<div class="virhe">⚠ '+h(T.virhe)+'</div>';
  if(T.viesti) out+='<div class="viesti">'+h(T.viesti)+'</div>';
  if(T.valmis){
    out+='<div class="paneeli"><h2>Rivi '+T.valmis.rivinro+' kirjoitettu</h2>'+
      '<p>Netto-omaisuus <strong>'+eur(T.valmis.netto)+' €</strong> (varat '+eur(T.valmis.plus)+
      ' €, velat '+eur(T.valmis.miinus)+' €). Peili data/netto.csv päivitetty.</p>'+
      '<p><a href="/">← raporttiin</a></p></div>';
    s.innerHTML=out; return;
  }
  if(!T.kentat){ s.innerHTML=out; return; }
  if(T.ensimmainen) out+='<div class="varo">Ensimmäinen ajo: peili data/netto.csv luotiin nyt. '+
    'Tarkista rivi rauhassa — kirjoitus on sinun napin takana.</div>';
  var t=T.tilanne;
  out+='<div class="paneeli"><h2>Rivi</h2>';
  if(t.tapa==='paivita'){
    out+='<p>Viimeinen rivi '+t.rivinro+' on jo tältä päivältä ('+h(t.pvm)+') → se päivitetään.</p>'+
      '<input type="hidden" name="tapa" value="paivita">';
  } else if(t.tapa==='vajaa'){
    out+='<p>Viimeinen rivi '+t.rivinro+' ('+h(t.pvm)+') on vajaa: päivämäärä on, luvut puuttuvat.</p>'+
      '<label class="valinta"><input type="radio" name="tapa" value="taydenna" checked> Täydennä rivi '+
      t.rivinro+' tämän päivän luvuilla (päivämääräksi '+h(T.pvm)+')</label>'+
      '<label class="valinta"><input type="radio" name="tapa" value="uusi"> Lisää uusi rivi '+(t.rivinro+1)+
      ', jätä vajaa rivi paikalleen</label>';
    var va=Object.keys(T.vajaa_arvot||{});
    if(va.length) out+='<p class="pikku">Vajaalla rivillä on jo: '+va.map(function(i){
      return h(T.otsikot[i])+' '+eur(T.vajaa_arvot[i]);}).join(', ')+'</p>';
  } else {
    out+='<p>Lisätään uusi rivi '+t.rivinro+' (edellinen rivi '+h(t.pvm)+').</p>'+
      '<input type="hidden" name="tapa" value="uusi">';
  }
  out+='<p class="pikku">Oletukset riviltä '+T.edellinen_rivinro+' ('+h(T.edellinen_pvm)+'). '+
    (T.kaavoja?'Laskentasolut toistetaan kaavoina edelliseltä riviltä.':'Laskentasolut kirjoitetaan arvoina.')+
    '</p></div>';
  out+='<div class="paneeli"><h2>'+h(T.pvm)+'</h2><table>'+
    '<tr><th></th><th>Sarake</th><th class="num">Arvo €</th><th>Lähde</th><th class="num">Edellinen</th></tr>';
  Object.keys(T.kentat).map(Number).sort(function(a,b){return a-b;}).forEach(function(i){
    var k=T.kentat[i], velka=i>=11&&i<=22;
    var merkki={ok:'✓',osittain:'~',kasin:'✎'}[k.tila]||'';
    out+='<tr class="'+k.tila+(velka?' velka':'')+'"><td class="sar">'+k.sarake+'</td>'+
      '<td>'+h(k.otsikko)+(velka?' <span class="pikku">(velka)</span>':'')+'</td>'+
      '<td class="num"><input class="luku '+(k.tila==='ok'?'haettu':k.tila==='osittain'?'osittain':'')+
      '" data-idx="'+i+'" value="'+(k.arvo===null?'':eur(k.arvo))+'"></td>'+
      '<td class="lahde"><span class="merkki">'+merkki+'</span>'+h(k.lahde)+
      (k.huomio?' — '+h(k.huomio):'')+'</td>'+
      '<td class="num pikku">'+(k.edellinen===null?'—':eur(k.edellinen))+'</td></tr>';
  });
  out+='<tr class="lask"><td class="sar">X</td><td>Plus (varat)</td><td class="num" id="l-plus"></td><td colspan="2"></td></tr>'+
    '<tr class="lask"><td class="sar">Y</td><td>Miinus (velat)</td><td class="num" id="l-miinus"></td><td colspan="2"></td></tr>'+
    '<tr class="lask"><td class="sar">B</td><td>Netto-omaisuus</td><td class="num" id="l-netto"></td><td colspan="2"></td></tr>'+
    '<tr class="lask"><td class="sar">Z</td><td>Asunto/autopaikka omaisuudesta</td><td class="num" id="l-z"></td><td colspan="2"></td></tr>'+
    '<tr class="lask"><td class="sar">AA</td><td>Net gearing</td><td class="num" id="l-aa"></td><td colspan="2"></td></tr>'+
    '</table><p class="pikku">✓ haettu rajapinnasta · ~ osittain, täydennä · ✎ käsin, oletuksena edellinen rivi. '+
    'Velat positiivisina lukuina.</p>'+
    '<div class="rivi"><button id="nappi-saldot" '+(kesken?'disabled':'')+'>Hae saldot pankista</button>'+
    '<span class="pikku">yksi haku per tili pankin neljästä vuorokausihausta</span></div>'+
    '<div class="rivi"><button class="paa" id="nappi-kirjoita" '+(kesken?'disabled':'')+'>Kirjoita taulukkoon</button>'+
    '<button id="nappi-uudelleen" '+(kesken?'disabled':'')+'>Lue uudelleen</button></div></div>';
  s.innerHTML=out;
  laske();
  document.querySelectorAll('input.luku').forEach(function(i){ i.addEventListener('input',laske); });
  el('nappi-saldot').addEventListener('click',function(){
    if(!confirm('Haetaanko saldot pankista? Kuluttaa yhden haun per tili.')) return;
    toiminto({toiminto:'saldot'},'Haetaan saldot pankista…');});
  el('nappi-uudelleen').addEventListener('click',function(){ toiminto({toiminto:'esitaytto'},'Luetaan taulukkoa…'); });
  el('nappi-kirjoita').addEventListener('click',function(){
    var tapa=(document.querySelector('input[name=tapa]:checked')||document.querySelector('input[name=tapa]')).value;
    var l=lue(), puuttuu=[];
    Object.keys(T.kentat).forEach(function(i){ if(l[i]===null&&T.kentat[i].edellinen!==null) puuttuu.push(T.kentat[i].otsikko); });
    if(puuttuu.length&&!confirm('Tyhjiä sarakkeita: '+puuttuu.join(', ')+'. Kirjoitetaanko silti?')) return;
    toiminto({toiminto:'kirjoita',luvut:l,tapa:tapa,rivit:T.rivit,viimeinen_pvm:T.viimeinen_pvm},'Kirjoitetaan…');
  });
}
function toiminto(data,teksti){
  if(kesken) return; kesken=true; el('tila').textContent=teksti||'…';
  api(data).then(function(v){ kesken=false; el('tila').textContent='';
      if(v.kentat||v.valmis||!T) T=v; else { T.virhe=v.virhe||''; T.viesti=v.viesti||''; }
      piirra(); })
    .catch(function(e){ kesken=false; el('tila').textContent='Yhteys palvelimeen katkesi: '+e; });
}
toiminto({toiminto:'esitaytto'},'Luetaan taulukkoa ja lähteitä…');
</script></main></body></html>
"""

NETTO_LUKKO = threading.Lock()


def netto_toiminto(nimi, p):
    """Selaimen lomakkeen toiminnot. Esitäyttö lukee, saldot hakee pankista
    käyttäjän pyynnöstä, kirjoita vie rivin — kaikki yhden lukon takana, jottei
    kaksi välilehteä kirjoita samaa riviä kahdesti."""
    cfg = lue_config()
    puutteet = netto_valmius(cfg)
    if puutteet:
        return {"ok": False, "virhe": "Netto-snapshotia ei ole otettu käyttöön. Puuttuu: "
                                      + "; ".join(puutteet) + ". Ohje: OHJE.md, Netto-omaisuus."}
    sheet_id = _netto_sheet_id(cfg)
    with NETTO_LUKKO:
        if nimi in ("esitaytto", "saldot"):
            viesti = ""
            if nimi == "saldot":
                viesti = "Saldot: " + "; ".join(netto_hae_saldot(cfg) or ["ei haettavia tilejä"])
            try:
                e = netto_esitaytto(cfg, sheet_id)
            except (NettoVirhe, OSError, ValueError) as err:
                return {"ok": False, "virhe": f"Keskeytetty: {err}", "viesti": viesti}
            e["otsikot"] = {str(i): e["kentat"][i]["otsikko"] for i in NETTO_SYOTETTAVAT}
            e["kentat"] = {str(i): k for i, k in e["kentat"].items()}
            e["vajaa_arvot"] = {str(i): v for i, v in e["vajaa_arvot"].items()}
            return {"ok": True, "viesti": viesti, **e}
        if nimi == "kirjoita":
            luvut = {}
            for i in NETTO_SYOTETTAVAT:
                luvut[i] = _netto_luku((p.get("luvut") or {}).get(str(i)))
            try:
                tulos = netto_kirjoita(cfg, sheet_id, luvut, siisti(str(p.get("tapa", ""))),
                                       p.get("rivit"), p.get("viimeinen_pvm"))
            except (NettoVirhe, OSError, ValueError, TypeError) as err:
                return {"ok": False, "virhe": f"Ei kirjoitettu: {err}"}
            return {"ok": True, "valmis": tulos}
    return {"ok": False, "virhe": f"tuntematon toiminto {nimi!r}"}


def _kysely_luku(polku, nimi):
    """Yksi kokonaisluku osoitteen kyselyosasta. urllib.parse olisi tähän
    järeä, ja se tuotaisiin vain tämän takia."""
    for pala in polku.partition("?")[2].split("&"):
        avain, _, arvo = pala.partition("=")
        if avain == nimi and arvo.isdigit():
            return int(arvo)
    return 0


VELHO_SIVU = r"""<!doctype html>
<html lang="fi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Rahaputki — pankkiyhteys</title>
<style>
:root { --muste:#26241f; --paperi:#f7f5f0; --vaalea:#eae6dd; --raja:#c9c3b8;
        --hyva:#2e7d5b; --huono:#b3502d; }
* { box-sizing:border-box }
body { font:15px/1.55 "Iowan Old Style","Palatino Linotype",Georgia,serif;
       color:var(--muste); background:var(--paperi); margin:0; padding:2rem 1rem 5rem }
main { max-width:900px; margin:0 auto; display:grid; grid-template-columns:210px 1fr;
       gap:2.5rem; align-items:start }
h1 { font-size:1.45rem; margin:0 0 .2rem; grid-column:1/-1 }
.johdanto { color:#6b665c; margin:0 0 1.6rem; grid-column:1/-1; max-width:62ch }
nav ol { list-style:none; margin:0; padding:0 }
nav li { margin:0 0 .2rem }
nav button { width:100%; text-align:left; font:inherit; background:none; cursor:pointer;
             line-height:1.3;
             border:1px solid transparent; border-radius:8px; padding:.55rem .7rem;
             display:flex; gap:.6rem; align-items:baseline }
nav button:hover { background:var(--vaalea) }
nav button[aria-current="step"] { background:#fff; border-color:var(--raja); font-weight:bold }
nav .nro { font:12px ui-monospace,Menlo,Consolas,monospace; color:#8a8578 }
nav .tila { display:block; font-size:.78em; color:#8a8578; font-weight:normal }
nav .valmis .tila { color:var(--hyva) }
nav .paluu { display:inline-block; margin:1rem 0 0 .7rem; font-size:.88em; color:#6b665c }
nav .kesken .tila { color:var(--huono) }
section.paneeli { background:#fff; border:1px solid var(--raja); border-radius:10px;
                  padding:1.4rem 1.6rem }
h2 { font-size:1.05rem; margin:0 0 .25rem }
.selite { color:#6b665c; font-size:.92em; margin:0 0 1.1rem; max-width:60ch }
h3 { font-size:.95rem; margin:1.4rem 0 .4rem }
p { max-width:62ch }
button.toiminto { font:inherit; padding:.4rem .9rem; border:1px solid var(--raja);
                  border-radius:6px; background:#fff; cursor:pointer }
button.toiminto:hover:enabled { background:var(--vaalea) }
button.toiminto:disabled { opacity:.45; cursor:not-allowed }
button.paa { background:var(--muste); color:var(--paperi); border-color:var(--muste) }
button.paa:hover:enabled { background:#3d3a33 }
a.paalinkki { display:inline-block; text-decoration:none; color:var(--paperi);
              background:var(--muste); border-radius:6px; padding:.45rem 1rem }
a.pikkupaa { padding:.15rem .6rem; font-size:.9em; margin:0 .2rem 0 0 }
input[type=text], textarea, select { font:inherit; width:100%; padding:.45rem .6rem;
       border:1px solid var(--raja); border-radius:6px; background:#fff }
textarea { min-height:5.5rem; font:12.5px/1.5 ui-monospace,Menlo,Consolas,monospace }
label { display:block; margin:.8rem 0 .3rem; font-size:.9em; color:#6b665c }
.rivi { display:flex; gap:.6rem; align-items:center; flex-wrap:wrap; margin:.8rem 0 0 }
.viesti, .virhe { padding:.6rem .8rem; border-radius:6px; margin:0 0 1rem }
.viesti { background:#e6f0e9; border:1px solid #b7d4c3 }
.varo { background:#f3e3c8; border:1px solid #ddc79a; padding:.6rem .8rem;
        border-radius:6px; margin:0 0 1rem }
.virhe { background:#f6e3dc; border:1px solid #dcae98 }
.kortti { border:1px solid var(--raja); border-radius:8px; padding:.8rem 1rem; margin:0 0 .6rem }
.kortti h4 { margin:0 0 .2rem; font-size:.95rem }
.kortti p { margin:0; font-size:.9em; color:#6b665c }
.valinta { cursor:pointer } .valinta:hover { background:var(--vaalea) }
.valinta[aria-pressed="true"] { border-color:var(--muste); background:#fbfaf7 }
table { width:100%; border-collapse:collapse; margin:.6rem 0 }
th, td { text-align:left; padding:.35rem .5rem .35rem 0; border-bottom:1px solid var(--vaalea) }
.pikku { font-size:.85em; color:#6b665c }
.seuraavaksi { background:#f4f1e9; border:1px solid var(--raja); border-radius:8px;
               padding:.9rem 1.1rem; margin:1rem 0 }
.seuraavaksi .iso { font-weight:bold; margin:0 0 .3rem }
.seuraavaksi p { margin:0 0 .5rem }
.kortti.tulos { background:#fbfaf7 }
details.vaihda { margin:1.4rem 0 0; border-top:1px solid var(--vaalea); padding-top:.8rem }
details.vaihda summary { cursor:pointer; color:#6b665c; font-size:.92em }
code.arvo { background:var(--vaalea); padding:.1rem .35rem; border-radius:4px;
            font:12.5px ui-monospace,Menlo,Consolas,monospace; word-break:break-all }
table.kentat th { font-weight:normal; color:#6b665c; white-space:nowrap;
                  vertical-align:top; padding-right:1rem }
.ohjeet { margin:.4rem 0 .8rem; padding-left:1.3rem }
.ohjeet li { margin:0 0 .45rem; max-width:60ch }
.pankkilista { max-height:19rem; overflow:auto; border:1px solid var(--raja);
               border-radius:8px; margin:.6rem 0 }
.pankkilista button { display:block; width:100%; text-align:left; font:inherit;
       background:none; border:0; border-bottom:1px solid var(--vaalea);
       padding:.5rem .8rem; cursor:pointer }
.pankkilista button:hover { background:var(--vaalea) }
:focus-visible { outline:2px solid var(--muste); outline-offset:2px }
@media (max-width:720px) { main { grid-template-columns:1fr; gap:1.2rem } }
</style></head><body><main>
<h1>Pankkiyhteys</h1>
<p class="johdanto">Tapahtumat tulevat pankista suoraan koneellesi. Voit palata
mihin tahansa vaiheeseen ja muuttaa valintaa — mikään ei lukitu.</p>
<nav><ol id="rail"></ol>
<a class="paluu" href="raportti.html">← Takaisin raporttiin</a></nav>
<section class="paneeli" id="paneeli"></section>
</main>
<script>
var T = null, kesken = false;
/* Avattu alilomake ja kenttien sisällöt pidetään muuttujissa, ei DOMissa:
   jokainen toiminto piirtää paneelin uusiksi, ja DOMiin jätetty tila katoaisi
   sen mukana. Juuri niin kävi: "Etsi koneelta" sulki lomakkeen ennen kuin
   löytynyttä avainta ehti valita. Kenttien arvot säilyvät samasta syystä —
   pitkää liitettyä komentoa ei saa joutua liittämään uudelleen virheen takia. */
var AVATTU = '', VIIME = '';
var SYOTE = {curl:'', sposti:'', polku:'', haku:'', koodi:'', psu:'', appid:''};

function e(s){ var d=document.createElement('div'); d.textContent=s==null?'':String(s);
               return d.innerHTML; }
function el(id){ return document.getElementById(id); }

function toiminto(nimi, data){
  if(kesken) return;
  kesken = true; VIIME = nimi; piirra();
  return fetch('api/velho', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(Object.assign({toiminto:nimi}, data||{}))})
    .then(function(r){ return r.json(); })
    .then(function(v){ T = v; kesken = false; piirra(); })
    .catch(function(err){ kesken = false;
      if(T) T.virhe = 'Yhteys palvelimeen katkesi: ' + err; piirra(); });
}

/* Vaiheen nimi kertoo mitä käyttäjä tekee, ei mitä ohjelma tallentaa.
   "Sovellus" oli toteutuksen sana: se on Enable Bankingin käsite, ei sen
   ihmisen, joka haluaa tilitapahtumansa näkyviin. Selite kertoo saman
   pidemmin, ja se näkyy paneelin otsikon alla — samasta listasta, jottei
   kahta kuvausta samasta vaiheesta pääse ajautumaan eri linjoille. */
var VAIHEET = [
  {avain:'sovellus', nimi:'Yhdistä Enable Banking',
   selite:'Rekisteröi Rahaputki-sovellus Enable Bankingin rajapintaan. Tehdään kerran.'},
  {avain:'pankit', nimi:'Yhdistä pankit',
   selite:'Valtuuta tapahtumien haku pankeistasi. Valtuutus uusitaan 90–180 päivän välein.'},
  {avain:'valmis', nimi:'Valmis',
   selite:'Pankkiyhteys on kytketty ja tapahtumat voi hakea.'}
];

function vaiheOtsikko(avain){
  var v = VAIHEET.filter(function(x){ return x.avain === avain; })[0];
  return '<h2>' + e(v.nimi) + '</h2><p class="selite">' + e(v.selite) + '</p>';
}

function vaiheenTila(v){
  if(v === 'sovellus'){
    if(T.sovellus.varmistettu) return ['valmis', 'yhteys toimii'];
    if(T.sovellus.app_id) return ['kesken', 'tarkistamatta'];
    return ['', 'ei vielä tehty'];
  }
  if(v === 'pankit'){
    var n = T.yhdistetyt.length;
    if(!n) return ['', 'ei tilejä'];
    var huono = T.yhdistetyt.filter(function(r){ return r.paivia !== null && r.paivia <= 14; });
    return huono.length ? ['kesken', huono.length + ' kaipaa uusintaa']
                        : ['valmis', n + (n===1?' tili':' tiliä')];
  }
  return T.yhdistetyt.length ? ['valmis', 'voit hakea'] : ['', 'odottaa pankkeja'];
}

function piirraRail(){
  el('rail').innerHTML = VAIHEET.map(function(v, i){
    var t = vaiheenTila(v.avain);
    return '<li class="' + t[0] + '"><button type="button" data-vaihe="' + v.avain + '"' +
      (T.vaihe === v.avain ? ' aria-current="step"' : '') + '>' +
      '<span class="nro">' + (i+1) + '</span><span>' + e(v.nimi) +
      '<span class="tila">' + e(t[1]) + '</span></span></button></li>';
  }).join('');
  Array.prototype.forEach.call(el('rail').querySelectorAll('button'), function(b){
    b.onclick = function(){ toiminto('vaihe', {vaihe: b.dataset.vaihe}); };
  });
}

/* Palaute kuuluu sinne, missä toiminto tehtiin. Paneelin yläreunaan
   piirretty ilmoitus jää näkymättä, kun nappi on pitkän lomakkeen alalaidassa:
   vastaus ilmestyy paikkaan, jota kukaan ei katso. Jokainen ilmoitus tietää
   siksi alueensa, ja alueet piirtävät sen omalla kohdallaan. */
function alue(){
  if(VIIME === 'luo_sovellus') return 'uusi';
  if(VIIME === 'kayta_avainta' || VIIME === 'avaimet') return 'avain';
  if(VIIME === 'tallenna' || VIIME === 'viimeistele' || VIIME === 'aloita') return 'pankki';
  return 'yla';
}
function ilmoitukset(mika){
  if((mika || 'yla') !== alue()) return '';
  var h = '';
  if(T.virhe) h += '<p class="virhe ilmo">' + e(T.virhe) + '</p>';
  if(T.viesti) h += '<p class="viesti ilmo">' + e(T.viesti) + '</p>';
  return h;
}

/* ---------------- vaihe 1: sovellus ---------------- */
function paneeliSovellus(){
  /* Vaihe 1 on kolme eri tilannetta, ei yksi lomake. Aiemmin sivu näytti aina
     kaikki vaihtoehdot, ja rekisteröinnin jälkeen käyttäjä jäi lomakkeen
     alalaitaan ilman tietoa siitä, mitä seuraavaksi pitää tehdä — vaikka
     seuraava askel on pakollinen: tilit on liitettävä sovellukseen portaalissa,
     tai haku ei toimi koskaan. Nyt jokaisessa tilanteessa on yksi selvä
     seuraava teko, ja loput ovat sen alla. */
  var s = T.sovellus, h = vaiheOtsikko('sovellus');

  if(!s.app_id){
    h += '<p>Tapahtumat haetaan <em>sinun omalla</em> Rahaputki-sovelluksellasi: ' +
         'tilitietosi kulkevat suoraan koneellesi eikä välissä ole muita palveluita. ' +
         'Sovelluksen avain jää tälle koneelle.</p>';
    h += kirjastolohko();
    h += '<h3>Valitse tapa</h3>' + reittikortit() + avattuLomake();
    return h;
  }

  h += '<div class="kortti tulos">' +
       '<h4>' + (s.varmistettu ? '\u2713 ' : '') + e(s.nimi || 'Rahaputki') +
       (s.ymparisto ? ' (' + e(s.ymparisto) + ')' : '') + '</h4>' +
       '<p>Tunnus: ' + e(s.app_id) + '<br>Avain: ' + e(s.avain || '\u2014') + '</p></div>';

  if(s.varmistettu){
    h += '<div class="seuraavaksi"><p class="iso">Yhteys toimii ja haku on käytettävissä</p>' +
         '<div class="rivi"><button class="toiminto paa" data-t="vaihe" data-vaihe="pankit">' +
         'Siirry yhdistämään pankit</button>' +
         '<button class="toiminto" data-t="varmista">Tarkista uudelleen</button></div></div>';
  } else {
    h += '<div class="seuraavaksi">' +
         '<p class="iso">Seuraavaksi: liitä tilit portaalissa</p>' +
         '<p>Enable Banking ei salli hakua ennen kuin tilisi on liitetty tähän ' +
         'sovellukseen. Avaa portaali, valitse sovellus ja liitä tilit ' +
         '(<strong>Link accounts</strong>). Palaa sitten tähän ja tarkista yhteys.</p>' +
         '<div class="rivi"><a class="paalinkki" target="_blank" rel="noopener" href="' +
         e(T.vakiot.portaali) + '">Avaa portaali</a>' +
         '<button class="toiminto paa" data-t="varmista">Tarkista yhteys</button></div>' +
         ilmoitukset('yla') + '</div>';
  }

  h += kirjastolohko();
  h += '<details class="vaihda"' + (AVATTU ? ' open' : '') + '>' +
       '<summary>Rekisteröi uudelleen tai vaihda avainta</summary>' +
       reittikortit() + avattuLomake() + '</details>';
  return h;
}

function kirjastolohko(){
  var h = '<h3>Kirjastot</h3>';
  if(T.kirjastot === null){
    return h + '<p class="pikku">Pankkihaku tarvitsee kirjastot pyjwt ja cryptography.</p>' +
      '<div class="rivi"><button class="toiminto" data-t="kirjastot">Tarkista</button></div>';
  }
  if(T.kirjastot){ return h + '<p class="pikku">\u2713 Kirjastot ovat asennettuna.</p>'; }
  return h + '<p class="pikku">Kirjastot puuttuvat. Asennus tehdään samalla Pythonilla, ' +
    'jolla tämä ohjelma pyörii.</p>' +
    '<div class="rivi"><button class="toiminto paa" data-t="asenna">Asenna nyt</button></div>';
}

function reittikortit(){
  function kortti(avain, otsikko, selite){
    return '<div class="kortti valinta" role="button" tabindex="0" data-avaa="' + avain + '"' +
      (AVATTU === avain ? ' aria-pressed="true"' : '') + '><h4>' + otsikko +
      '</h4><p>' + selite + '</p></div>';
  }
  return kortti('uusi', 'Rekisteröi Rahaputki puolestani',
      'Nopein tapa. Rahaputki rekisteröityy sinun omaksi sovellukseksesi, ja avain ' +
      'syntyy tällä koneella eikä käy selaimen kautta.') +
    kortti('avain', 'Rahaputki on jo rekisteröity',
      'Otetaan käyttöön rekisteröinnin .pem-avaintiedosto.') +
    kortti('lomake', 'Rekisteröin itse portaalin lomakkeella',
      'Täytät kentät käsin. Rahaputki kertoo mitä niihin kuuluu.');
}

function avattuLomake(){
  if(AVATTU === 'uusi') return alilomakeUusi();
  if(AVATTU === 'avain') return alilomakeAvain();
  if(AVATTU === 'lomake') return alilomakeLomake();
  return '';
}

function alilomakeUusi(){
  // Rekisteröinnin jälkeen varoitus korvaamisesta on väärässä ajassa: korvaus
  // on jo tapahtunut, ja punainen laatikko "uusi rekisteröinti korvaa vanhan"
  // onnistumisen yläpuolella lukee kuin virhe. Tulos syrjäyttää varoituksen.
  var tulos = rekisterointiTulos();
  return '<h3>Rekisteröi Rahaputki</h3>' +
    (T.sovellus.app_id && !tulos ?
      '<p class="varo">Sinulla on jo rekisteröity sovellus (' + e(T.sovellus.app_id) +
      '). Uusi rekisteröinti <strong>korvaa sen tunnukset tällä koneella</strong>, ja ' +
      'uusi sovellus pitää aktivoida portaalissa ennen kuin haku toimii. Vanha ' +
      'sovellus jää Enable Bankingiin ennalleen — voit palata siihen valitsemalla ' +
      '"Rahaputki on jo rekisteröity" ja antamalla sen tunnuksen.</p>' : '') +
    '<ol class="ohjeet">' +
    '<li><a class="paalinkki pikkupaa" target="_blank" rel="noopener" ' +
      'href="https://enablebanking.com/cp/applications">Avaa portaali</a> ja ' +
      '<strong>kirjaudu sähköpostiosoitteellasi</strong>. Salasanaa ei ole — saat ' +
      'sähköpostiisi linkin, jota klikkaamalla pääset sisään.</li>' +
    '<li>Vieritä sivun alaosaan. Siellä lukee, että sovelluksen voi rekisteröidä ' +
      'rajapinnan kautta tai <strong>command line interface</strong> -tavalla. ' +
      'Klikkaa tuota korostettua tekstiä.</li>' +
    '<li>Esiin tulee laatikko, jonka sisältö alkaa sanalla <code>curl</code>. ' +
      'Klikkaa laatikkoa, valitse kaikki (Cmd-A / Ctrl-A) ja kopioi (Cmd-C / Ctrl-C).</li>' +
    '<li>Liitä komento alla olevaan kenttään.</li></ol>' +
    '<p class="pikku">Komento sisältää tunnin voimassa olevan tunnuksen. Käsittele ' +
    'sitä kuin salasanaa: se ei mene minnekään muualle kuin tälle koneelle.</p>' +
    '<label for="curl">Portaalista kopioitu komento</label>' +
    '<textarea id="curl" data-syote="curl" placeholder="curl -X POST https://enablebanking.com/api/applications ...">' + e(SYOTE.curl) + '</textarea>' +
    '<label for="sposti">Sähköpostiosoitteesi tietosuoja-asioita varten (vapaaehtoinen)</label>' +
    '<input type="text" id="sposti" data-syote="sposti" value="' + e(SYOTE.sposti) + '" placeholder="oma@osoite.fi">' +
    '<div class="rivi"><button class="toiminto paa" data-t="luo_sovellus">Rekisteröi</button></div>' +
    // Tulos kertoo saman kuin viesti ja enemmän: kaksi kuittausta samasta
    // asiasta peräkkäin lukee kuin kaksi eri tapahtumaa.
    (tulos || ilmoitukset('uusi'));
}

function rekisterointiTulos(){
  /* Onnistuminen ei ole pelkkä vihreä rivi: se on kohta, jossa käyttäjän pitää
     tietää mitä seuraavaksi tapahtuu. Seuraava teko on tässä, ei ylhäällä. */
  if(VIIME !== 'luo_sovellus' || T.virhe || !T.sovellus.app_id) return '';
  return '<div class="seuraavaksi"><p class="iso">Rekisteröity</p>' +
    '<p>Tunnus <code class="arvo">' + e(T.sovellus.app_id) + '</code>, avain ' +
    'tallennettu tälle koneelle.</p>' +
    '<p><strong>Seuraavaksi:</strong> liitä tilisi tähän sovellukseen portaalissa ' +
    '(Link accounts). Ilman sitä haku ei toimi.</p>' +
    '<div class="rivi"><a class="paalinkki" target="_blank" rel="noopener" href="' +
    e(T.vakiot.portaali) + '">Avaa portaali</a>' +
    '<button class="toiminto paa" data-t="varmista">Tarkista yhteys</button></div></div>';
}

function kentta(nimi, arvo){
  return '<tr><th scope="row">' + e(nimi) + '</th><td><code class="arvo">' +
         e(arvo) + '</code></td></tr>';
}

function alilomakeLomake(){
  var v = T.vakiot;
  return '<h3>Rekisteröinti portaalin lomakkeella</h3>' +
    '<ol class="ohjeet">' +
    '<li><a class="paalinkki pikkupaa" target="_blank" rel="noopener" href="' +
      e(v.portaali) + '">Avaa portaali</a> ja kirjaudu sähköpostiosoitteellasi.</li>' +
    '<li>Valitse ylhäältä <strong>API applications</strong> ja vieritä kohtaan ' +
      '<strong>Add a new application</strong>.</li>' +
    '<li>Täytä kentät alla olevilla arvoilla. <strong>Environment: Production</strong>, ' +
      'ja avaimen luonnissa jätä ensimmäinen vaihtoehto valituksi (selain luo ' +
      'avaimen ja lataa .pem-tiedoston).</li>' +
    '<li>Klikkaa <strong>Register</strong>. Selain lataa .pem-tiedoston.</li>' +
    '<li>Palaa tähän, valitse <strong>Rahaputki on jo rekisteröity</strong> ja ota ' +
      'ladattu tiedosto käyttöön.</li></ol>' +
    '<table class="kentat"><tbody>' +
    kentta('Application name', v.nimi) +
    kentta('Allowed redirect URLs', v.paluuosoite) +
    kentta('Application description', v.kuvaus) +
    kentta('Privacy URL', v.tietosuoja) +
    kentta('Terms URL', v.ehdot) +
    '</tbody></table>' +
    '<p class="pikku">Paluuosoite on se, johon pankki palauttaa sinut ' +
    'tunnistautumisen jälkeen. Sen on oltava täsmälleen tuo — muuten valtuutus ' +
    'ei lähde käyntiin. Sähköpostikenttään tulee <strong>sinun</strong> ' +
    'osoitteesi: sovellus on sinun.</p>';
}

function alilomakeAvain(){
  var h = '<h3>Olemassa oleva avain</h3>' +
    '<p>Avaintiedoston nimi on sovelluksen tunnus, esimerkiksi ' +
    '<code>590999ea-….pem</code>.</p>' +
    '<div class="rivi"><button class="toiminto" data-t="avaimet">Etsi koneelta</button></div>';
  if(T.avainehdokkaat.length){
    h += '<table><tbody>' + T.avainehdokkaat.map(function(a){
      return '<tr><td>' + e(a.lyhyt) + (a.oma ? '' :
        ' <span class="pikku">(koneen yhteinen kansio)</span>') + '</td>' +
        '<td style="text-align:right"><button class="toiminto" data-t="kayta_avainta" ' +
        'data-polku="' + e(a.polku) + '">Käytä tätä</button></td></tr>';
    }).join('') + '</tbody></table>';
  }
  if(T.avain_odottaa){
    h += '<div class="kortti"><h4>' + e(T.avain_odottaa.nimi) + '</h4>' +
      '<p>Tiedoston nimi ei kerro sovelluksen tunnusta. Löydät sen ' +
      'portaalin sovellussivulta kohdasta Application ID.</p>' +
      '<label for="appid">Sovelluksen tunnus (Application ID)</label>' +
      '<input type="text" id="appid" data-syote="appid" value="' + e(SYOTE.appid) +
      '" placeholder="590999ea-6025-4378-8b24-fcb3d8b99804">' +
      '<div class="rivi"><button class="toiminto paa" data-t="kayta_avainta" ' +
      'data-polku="' + e(T.avain_odottaa.polku) + '">Käytä tätä avainta</button>' +
      '<a class="pikku" target="_blank" rel="noopener" ' +
      'href="https://enablebanking.com/cp/applications">Avaa portaali</a></div></div>';
  }
  h += '<label for="polku">tai kirjoita polku</label>' +
       '<input type="text" id="polku" data-syote="polku" value="' + e(SYOTE.polku) + '" placeholder="~/Lataukset/590999ea-….pem">' +
       '<div class="rivi"><button class="toiminto" data-t="kayta_avainta">Käytä</button></div>';
  return h + ilmoitukset('avain');
}

/* ---------------- vaihe 2: pankit ---------------- */
function paneeliPankit(){
  var h = vaiheOtsikko('pankit') + ilmoitukset();
  if(!T.sovellus.app_id){
    // Ei piiloteta sitä mitä käyttäjällä jo on: yhdistetyt pankit ovat
    // tosiasia configissa, vaikka tämän koneen tunnukset puuttuisivat.
    h += '<p class="virhe">Sovellus ja avain puuttuvat tältä koneelta, joten uutta ' +
         'pankkia ei voi nyt yhdistää eikä valtuutusta uusia.</p>' +
         '<div class="rivi"><button class="toiminto paa" data-t="vaihe" data-vaihe="sovellus">' +
         'Tee vaihe 1</button></div>';
  }
  if(T.yhdistetyt.length){
    h += '<h3>Yhdistetyt tilit</h3><table><thead><tr><th>Tili</th><th>Pankki</th>' +
         '<th>Valtuutus</th><th></th></tr></thead><tbody>' +
      T.yhdistetyt.map(function(r){
        var tila = r.paivia === null ? 'ei tiedossa'
                 : (r.paivia < 0 ? 'vanhentui ' + r.asti : r.paivia + ' pv jäljellä');
        // Uusiminen koskee koko pankkia. Jos pankkia ei tiedetä (rivi on
        // valtuutettu ennen kuin nimi alettiin tallentaa), vie pankkilistaan
        // sen sijaan että arvattaisiin väärä pankki.
        var nappi = r.pankki
          ? '<button class="toiminto" data-t="valitse-haku" data-pankki="' + e(r.pankki) +
            '">Uusi valtuutus</button>'
          : '<button class="toiminto" data-t="pankkilistaan">Valitse pankki</button>';
        return '<tr><td>' + e(r.tili) + '</td><td class="pikku">' +
          (r.pankki ? e(r.pankki) : 'ei tiedossa') + '</td><td' +
          (r.paivia !== null && r.paivia <= 14 ? ' style="color:var(--huono)"' : '') +
          '>' + e(tila) + '</td><td style="text-align:right">' + nappi + '</td></tr>';
      }).join('') + '</tbody></table>' +
      '<p class="pikku">Valtuutus uusitaan pankeittain: saman pankin kaikki tilit ' +
      'uusiutuvat kerralla. Pankki tiedetään niistä riveistä, jotka on valtuutettu ' +
      'tällä ohjelmalla — vanhemmilta riveiltä se puuttuu, eikä sitä arvata.</p>';
  }

  if(T.pankkivaihe === 'valinta' && T.sovellus.app_id){
    h += '<h3 id="pankkivalinta">' + (T.yhdistetyt.length ? 'Lisää pankki' : 'Yhdistä ensimmäinen pankki') + '</h3>';
    h += '<label for="haku">Hae pankkia</label>' +
         '<input type="text" id="haku" data-syote="haku" value="' + e(SYOTE.haku || T.haku) + '" placeholder="esim. OP">' +
         '<div class="rivi"><button class="toiminto" data-t="pankit">Hae lista</button>' +
         '<span class="pikku">maa: ' + e(T.maa) + '</span></div>';
    var lista = T.pankit;
    if(T.haku){
      var hs = T.haku.toLowerCase();
      lista = lista.filter(function(a){ return a.name.toLowerCase().indexOf(hs) >= 0; });
    }
    if(lista.length){
      h += '<div class="pankkilista">' + lista.map(function(a){
        var yritys = (a.psu.length === 1 && a.psu[0] !== 'personal') ? ' — vain yritystilit' : '';
        return '<button type="button" data-t="valitse" data-pankki="' + e(a.name) + '">' +
               e(a.name) + '<span class="pikku">' + e(yritys) + '</span></button>';
      }).join('') + '</div>';
    }
  }

  if(T.pankkivaihe === 'tunnistaudu' && T.valinta){
    h += '<h3>' + e(T.valinta.name) + '</h3>';
    if(!T.auth.url){
      if(T.valinta.psu.length > 1){
        h += '<label for="psu">Tilityyppi</label><select id="psu">' +
          T.valinta.psu.map(function(x){
            return '<option value="' + e(x) + '">' +
              (x === 'business' ? 'Yritystili' : x === 'personal' ? 'Henkilötili' : e(x)) +
              '</option>'; }).join('') + '</select>';
      } else {
        h += '<p class="pikku">Tilityyppi: ' +
             e(T.valinta.psu[0] === 'business' ? 'yritystili' : 'henkilötili') + '</p>';
      }
      h += '<div class="rivi"><button class="toiminto paa" data-t="aloita">' +
           'Aloita tunnistautuminen</button>' +
           '<button class="toiminto" data-t="peru_pankki">Valitse toinen pankki</button></div>' +
           ilmoitukset('pankki');
    } else {
      h += '<p>Avaa tunnistautuminen ja kirjaudu pankkiisi. Pankki palauttaa sinut ' +
           'osoitteeseen <code class="arvo">' + e(T.auth.redirect) + '</code>, ja se ' +
           'sivu näyttää tyhjältä lomakkeelta — se on kunnossa. Tunnistautumiskoodi ' +
           'on selaimen osoiterivillä, ei sivulla. <strong>Kopioi koko osoiterivi</strong> ' +
           'ja liitä se tähän.</p>' +
           '<div class="rivi"><a class="paalinkki" target="_blank" rel="noopener" href="' +
           e(T.auth.url) + '">Avaa pankin tunnistautuminen</a></div>' +
           '<label for="koodi">Osoiterivi pankista palanneelta sivulta</label>' +
           '<input type="text" id="koodi" data-syote="koodi" value="' + e(SYOTE.koodi) + '" placeholder="https://…?code=…">' +
           '<div class="rivi"><button class="toiminto paa" data-t="viimeistele">Jatka</button>' +
           '<button class="toiminto" data-t="peru_pankki">Peru</button></div>' + ilmoitukset('pankki');
    }
  }

  if(T.pankkivaihe === 'nimet' && T.tilit.length){
    h += '<h3>Nimeä tilit</h3><p>Nimi näkyy raportissa. Nimet OP-tili ja S-Pankki ' +
         'tulkitaan pankin omassa CSV-muodossa, muut yleisessä.</p>' +
         '<table><thead><tr><th>Mukaan</th><th>Tili</th><th>Nimi raportissa</th></tr></thead><tbody>' +
      T.tilit.map(function(t, i){
        return '<tr><td><input type="checkbox" class="mukaan" data-i="' + i + '" checked></td>' +
          '<td class="pikku">' + e(t.tunniste || t.uid.slice(0,8)) + '<br>' + e(t.kuvaus) +
          (t.tuttu ? '<br>tuttu tili' : '') + '</td>' +
          '<td><input type="text" class="nimi" data-i="' + i + '" value="' + e(t.ehdotus) + '"></td></tr>';
      }).join('') + '</tbody></table>' +
      '<div class="rivi"><button class="toiminto paa" data-t="tallenna">Tallenna tilit</button>' +
      '<button class="toiminto" data-t="peru_pankki">Peru</button></div>' + ilmoitukset('pankki');
  }
  return h;
}

/* ---------------- vaihe 3: valmis ---------------- */
function paneeliValmis(){
  var h = vaiheOtsikko('valmis') + ilmoitukset();
  if(!T.yhdistetyt.length){
    return h + '<p>Yhtään pankkia ei ole vielä yhdistetty.</p>' +
      '<div class="rivi"><button class="toiminto paa" data-t="vaihe" data-vaihe="pankit">' +
      'Yhdistä pankki</button></div>';
  }
  h += '<p>Pankkiyhteys on kytketty. Raportissa <strong>Hae pankkitapahtumat</strong> ' +
       'noutaa tapahtumat ja lukee ne kirjanpitoon.</p>' +
       '<table><tbody>' + T.yhdistetyt.map(function(r){
         return '<tr><td>' + e(r.tili) + '</td><td class="pikku">' +
                (r.pankki ? e(r.pankki) : '') + '</td></tr>'; }).join('') + '</tbody></table>' +
       '';
  return h;
}

function piirra(){
  if(!T){ el('paneeli').innerHTML = '<p>Ladataan…</p>'; return; }
  piirraRail();
  var p = T.vaihe === 'pankit' ? paneeliPankit()
        : T.vaihe === 'valmis' ? paneeliValmis() : paneeliSovellus();
  el('paneeli').innerHTML = p;
  if(kesken){
    Array.prototype.forEach.call(document.querySelectorAll('button.toiminto'),
      function(b){ b.disabled = true; b.textContent = b.textContent; });
  }
  sido();
  var ilmo = document.querySelector('.ilmo');
  if(ilmo) ilmo.scrollIntoView({block:'nearest'});
}

function sido(){
  Array.prototype.forEach.call(document.querySelectorAll('[data-syote]'), function(kentta){
    kentta.oninput = function(){ SYOTE[kentta.dataset.syote] = kentta.value; };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-avaa]'), function(k){
    k.onclick = function(){ AVATTU = k.dataset.avaa; piirra(); };
    k.onkeydown = function(ev){ if(ev.key === 'Enter' || ev.key === ' '){ ev.preventDefault(); k.onclick(); } };
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-t]'), function(b){
    b.onclick = function(){
      var t = b.dataset.t, d = {};
      if(t === 'vaihe'){ d.vaihe = b.dataset.vaihe; }
      else if(t === 'valitse'){ d.pankki = b.dataset.pankki; }
      else if(t === 'pankkilistaan'){
        /* Nappi ei saa olla tyhjä ele: pelkkä tilan nollaus ei näytä miltään,
           koska valintalohko oli jo sivulla alempana. Haetaan lista ja
           vieritetään siihen, jolloin klikkauksella on näkyvä seuraus. */
        toiminto('peru_pankki')
          .then(function(){ return toiminto('pankit', {haku: SYOTE.haku, maa: T.maa}); })
          .then(function(){
            var kohta = el('pankkivalinta');
            if(kohta) kohta.scrollIntoView({block:'start'});
          });
        return;
      }
      else if(t === 'valitse-haku'){
        // Uusi valtuutus: haetaan lista ja valitaan sama pankki
        toiminto('pankit', {haku: b.dataset.pankki, maa: T.maa}).then(function(){
          toiminto('valitse', {pankki: b.dataset.pankki});
        });
        return;
      }
      else if(t === 'kayta_avainta'){
        d.polku = b.dataset.polku || SYOTE.polku; d.app_id = SYOTE.appid;
      }
      else if(t === 'luo_sovellus'){
        d.curl = SYOTE.curl; d.sposti = SYOTE.sposti;
      }
      else if(t === 'pankit'){ d.haku = SYOTE.haku; d.maa = T.maa; }
      else if(t === 'aloita'){ d.psu = el('psu') ? el('psu').value : ''; }
      else if(t === 'viimeistele'){ d.koodi = SYOTE.koodi; }
      else if(t === 'tallenna'){
        d.valinnat = T.tilit.map(function(x, i){
          var n = document.querySelector('.nimi[data-i="' + i + '"]');
          var m = document.querySelector('.mukaan[data-i="' + i + '"]');
          return {uid: x.uid, tunniste: x.tunniste,
                  tili: n ? n.value : x.ehdotus, mukaan: m ? m.checked : true};
        });
      }
      toiminto(t, d);
    };
  });
}

fetch('api/velho', {method:'POST', headers:{'Content-Type':'application/json'},
  body: JSON.stringify({toiminto:'kirjastot'})})
  .then(function(r){ return r.json(); })
  .then(function(v){
    T = v;
    var p = new URLSearchParams(location.search).get('pankki');
    if(p){ T.vaihe = 'pankit';
      toiminto('pankit', {haku:p, maa:T.maa}).then(function(){ toiminto('valitse', {pankki:p}); });
    } else { piirra(); }
  });
</script></body></html>
"""


# ============ selainvelho: tila jota voi muuttaa, ei kysymysjono ==========
# Terminaalivelho kysyy kysymykset jonossa, ja jonossa mennyttä kysymystä ei
# ole enää olemassa: tehtyä valintaa ei voi vaihtaa katsomatta sitä uudelleen.
# Selaimessa se on väärä malli. Täällä on tila, johon jokainen vaihe kirjoittaa
# ja josta jokainen vaihe voi lukea — mihin tahansa vaiheeseen voi palata, ja
# valinnan muuttaminen mitätöi vain ne vaiheet, jotka siitä oikeasti riippuvat.

def _velho_alkutila():
    return {"vaihe": "sovellus",
            "kirjastot": None,
            "sovellus": {"app_id": "", "avain": "", "varmistettu": False,
                         "nimi": "", "reitti": "", "ymparisto": "", "aktiivinen": None},
            "avainehdokkaat": [], "avain_odottaa": None,
            "maa": "FI", "haku": "", "pankit": [],
            "pankkivaihe": "valinta", "valinta": None,
            "auth": {"url": "", "redirect": ""},
            "istunto": None, "tilit": [],
            "viesti": "", "virhe": "", "tekeilla": ""}


VELHO = _velho_alkutila()
VELHO_LUKKO = threading.Lock()


def _kirjastot_ok():
    try:
        import jwt  # noqa: F401
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def _asenna_kirjastot():
    """pip samalla tulkilla jolla ohjelma pyörii, jottei paketti eksy toiseen
    Python-asennukseen. Palauttaa virheen kuvauksen tai tyhjän."""
    import subprocess
    viimeisin = ""
    for lisa in ([], ["--user"], ["--user", "--break-system-packages"]):
        try:
            tulos = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                                    *lisa, "pyjwt", "cryptography"],
                                   capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError) as e:
            return f"asennus ei käynnistynyt: {e}"
        if tulos.returncode == 0 and _kirjastot_ok():
            return ""
        viimeisin = siisti(tulos.stderr or tulos.stdout)[:200]
    return viimeisin or "asennus ei onnistunut"


def _velho_yhdistetyt(cfg):
    """Yhdistetyt tilit valtuutuksineen.

    Rivi on tili, ei pankki. Pankki tiedetään vain niistä tileistä, jotka on
    valtuutettu sen jälkeen kun pankin nimi alettiin tallentaa; vanhemmilla
    riveillä sitä ei ole. Aiemmin ne niputettiin nimen puuttuessa yhteen
    ryhmään, jolloin viisi tiliä näytti yhdeltä pankilta — luku, joka ei ollut
    väärässä muodossa vaan yksinkertaisesti väärin."""
    tila = lue_pankkitila()
    ulos = []
    for t in ((cfg.get("pankkihaku") or {}).get("tilit") or []):
        aid = str(t.get("account_id", ""))
        if _on_paikanpitaja(aid):
            continue
        tt = tila.get(aid, {})
        pankki = siisti(str(tt.get("pankki") or t.get("pankki") or ""))
        asti = tt.get("valtuutus_asti") or ""
        ulos.append({"tili": t.get("tili", "") or tt.get("tili", ""),
                     "pankki": pankki, "asti": asti,
                     "paivia": _paivia_jaljella(asti) if asti else None})
    return sorted(ulos, key=lambda x: (x["pankki"].lower(), x["tili"].lower()))


def _velho_tunnukset_tilaan():
    """Täytä sovellustila tallennetuista tunnuksista, jos se on tyhjä.

    Ilman tätä velho aloitti aina tyhjältä pöydältä: se ei lukenut
    pankkihaku.env-tiedostoa lainkaan, joten palaava käyttäjä näki "ei vielä
    tehty" vaikka sovellus oli rekisteröity kuukausia sitten. Varmistettu jää
    epätodeksi — tallennettu tunnus kertoo että rekisteröinti on tehty, ei
    sitä että haku toimii."""
    if VELHO["sovellus"].get("app_id"):
        return
    try:
        a = _eb_asetukset()
    except (OSError, ValueError):
        return
    if not a.get("EB_APP_ID"):
        return
    VELHO["sovellus"].update(app_id=a["EB_APP_ID"],
                             avain=siisti(str(a.get("EB_KEY_PATH", ""))),
                             reitti="tallennettu")


def velho_julkinen():
    """Tila selaimelle. Salaisuuksia ei lähetetä: avaimesta vain polku."""
    _velho_tunnukset_tilaan()
    cfg = lue_config() or {}
    v = VELHO
    return {"ok": True, "vaihe": v["vaihe"], "kirjastot": v["kirjastot"],
            "sovellus": v["sovellus"], "avainehdokkaat": v["avainehdokkaat"],
            "avain_odottaa": v["avain_odottaa"],
            "maa": v["maa"], "haku": v["haku"],
            "pankit": [{"name": a.get("name", ""), "country": a.get("country", ""),
                        "psu": _psu_tyypit(a)} for a in v["pankit"]],
            "pankkivaihe": v["pankkivaihe"], "valinta": v["valinta"],
            "auth": v["auth"], "tilit": v["tilit"],
            "yhdistetyt": _velho_yhdistetyt(cfg),
            "vakiot": {"paluuosoite": EB_TESTIPALUU, "kuvaus": EB_KUVAUS,
                       "portaali": EB_PORTAALI, "nimi": "Rahaputki",
                       "tietosuoja": f"{EHDOT}/tietosuoja.md",
                       "ehdot": f"{EHDOT}/kayttoehdot.md"},
            "viesti": v["viesti"], "virhe": v["virhe"]}


def _velho_nollaa_pankki():
    VELHO.update(pankkivaihe="valinta", valinta=None,
                 auth={"url": "", "redirect": ""}, istunto=None, tilit=[])


def _velho_tunnusrivi():
    """Millä tunnuksilla kutsu tehtiin. Kun sama kutsu onnistuu terminaalissa
    ja epäonnistuu selaimessa, ero on käytännössä aina tässä — ja ilman tätä
    riviä sitä ei voi nähdä, vain arvata."""
    try:
        a = _eb_asetukset()
        tunnus = a["EB_APP_ID"] or "(puuttuu)"
        return f"sovellus {tunnus}, tunnukset {_env_polku()}"
    except (OSError, ValueError):
        return "tunnuksia ei saatu luettua"


def velho_toiminto(nimi, p):
    """Yksi toiminto, uusi tila. Jokainen palaa samaan muotoon, joten sivu ei
    tarvitse tietoa siitä mikä onnistui — se piirtää tilan uudelleen."""
    v = VELHO
    v["viesti"] = v["virhe"] = ""

    if nimi == "vaihe":
        v["vaihe"] = siisti(str(p.get("vaihe", ""))) or v["vaihe"]

    elif nimi == "kirjastot":
        v["kirjastot"] = _kirjastot_ok()

    elif nimi == "asenna":
        virhe = _asenna_kirjastot()
        v["kirjastot"] = _kirjastot_ok()
        v["virhe"] = virhe
        v["viesti"] = "" if virhe else "Kirjastot asennettu."

    elif nimi == "avaimet":
        v["avainehdokkaat"] = [{"polku": str(polku), "lyhyt": _lyhenna_polku(polku),
                                "oma": bool(oma)} for polku, oma in _etsi_avaimet()]
        if not v["avainehdokkaat"]:
            v["viesti"] = "Avaintiedostoa ei löytynyt tavallisista kansioista."

    elif nimi == "kayta_avainta":
        polku = Path(_siivoa_polku(str(p.get("polku", "")))).expanduser()
        annettu = siisti(str(p.get("app_id", "")))
        if not polku.is_file():
            v["virhe"] = f"Tiedostoa ei löydy: {polku}"
        else:
            # Portaalin lomakkeesta ladatun avaimen nimi on sovelluksen tunnus,
            # mutta rajapinnan kautta luodun tai käsin uudelleennimetyn ei ole.
            # Silloin tunnus kysytään sen sijaan että avain hylättäisiin — juuri
            # se avain, joka käyttäjällä on, ei saa olla se jota ei kelpuuteta.
            app_id = polku.stem if UUID_KUVIO.match(polku.stem) else annettu
            if not app_id:
                v["avain_odottaa"] = {"polku": str(polku), "nimi": polku.name}
                v["viesti"] = ("Tiedoston nimi ei ole sovelluksen tunnus. "
                               "Kopioi tunnus (Application ID) portaalista alle.")
            elif not UUID_KUVIO.match(app_id):
                v["avain_odottaa"] = {"polku": str(polku), "nimi": polku.name}
                v["virhe"] = ("Tunnus ei näytä sovelluksen tunnukselta. Se on "
                              "muotoa 590999ea-6025-4378-8b24-fcb3d8b99804.")
            else:
                kohde = _talleta_avain(polku, siirra=True)
                _kirjoita_env({"EB_APP_ID": app_id, "EB_KEY_PATH": _lyhenna_polku(kohde)})
                v["sovellus"].update(app_id=app_id, avain=_lyhenna_polku(kohde),
                                     reitti="avain", varmistettu=False, nimi="")
                v["avain_odottaa"] = None
                v["viesti"] = "Avain otettu käyttöön. Tarkista vielä yhteys."

    elif nimi == "luo_sovellus":
        token = _poimi_token(str(p.get("curl", "")))
        if not token:
            v["virhe"] = ("Komennosta ei löytynyt tunnusta. Kopioi koko komento "
                          "portaalista — se alkaa sanalla curl ja sisältää sanan Bearer.")
        else:
            try:
                pem_teksti, varmenne = _luo_avainpari()
                vastaus = _rekisteroi_sovellus(token, varmenne,
                                               gdpr_email=siisti(str(p.get("sposti", ""))))
                app_id = _sovellus_id(vastaus)
                if not app_id:
                    v["virhe"] = ("Rekisteröinti meni läpi, mutta tunnusta ei "
                                  "löytynyt vastauksesta.")
                else:
                    polku = _talleta_uusi_avain(pem_teksti, app_id)
                    _kirjoita_env({"EB_APP_ID": app_id,
                                   "EB_KEY_PATH": _lyhenna_polku(polku),
                                   "EB_SOVELLUS_OK": app_id})
                    v["sovellus"].update(app_id=app_id, avain=_lyhenna_polku(polku),
                                         reitti="uusi", varmistettu=False, nimi="")
                    v["viesti"] = ("Rahaputki rekisteröity. Avain tallennettu "
                                   "tälle koneelle.")
            except EBVirhe as e:
                v["virhe"] = ("Tunnus ei kelvannut (se vanhenee tunnissa). Lataa "
                              "portaalin sivu uudelleen ja kopioi komento uudestaan."
                              if e.koodi in (401, 403) else
                              f"Rekisteröinti epäonnistui ({e.koodi}): {e.runko}")
            except (OSError, ValueError) as e:
                v["virhe"] = f"Rekisteröinti epäonnistui: {e}"

    elif nimi == "varmista":
        # Sovelluksen lukeminen onnistuu myös aktivoimattomalta sovellukselta,
        # joten pelkkä /application ei kerro toimiiko haku. Se pitää kokeilla:
        # pankkilista on kevyin oikea kutsu eikä kuluta tilikohtaista
        # hakubudjettia. Ensimmäinen versio ilmoitti "yhteys toimii" pelkän
        # sovelluksen luvun perusteella, ja seuraava ruutu kaatui virheeseen
        # "Application is not active" — väärä vastaus väärään kysymykseen.
        v["sovellus"]["varmistettu"] = False
        try:
            app = eb_sovellus() or {}
            v["sovellus"]["nimi"] = siisti(str(_kentta(app, "name") or ""))
            v["sovellus"]["ymparisto"] = str(_kentta(app, "environment") or "").upper()
            aktiivinen = _kentta(app, "active")
            v["sovellus"]["aktiivinen"] = aktiivinen
        except EBVirhe as e:
            v["virhe"] = ("Avain ja sovelluksen tunnus eivät ole samasta "
                          "sovelluksesta. Valitse oikea avain uudelleen."
                          if e.koodi in (401, 403) else
                          f"Enable Banking vastasi {e.koodi}: {e.runko}")
            return velho_julkinen()
        except Exception as e:
            v["virhe"] = f"Avainta ei voitu käyttää: {e}"
            return velho_julkinen()
        try:
            eb_pankkilista(v["maa"])
        except EBVirhe as e:
            if e.koodi == 403 and "not active" in str(e.runko).lower():
                v["virhe"] = (
                    f"({_velho_tunnusrivi()}) "
                    "Avain kelpaa, mutta Enable Banking ei ole aktivoinut "
                    "sovellusta: haku ei vielä toimi. Käy portaalin "
                    "sovellussivulla ja liitä tilisi sovellukseen (Link "
                    "accounts) — ilmaisessa, omiin tileihin rajatussa tilassa "
                    "se on se vaihe, joka puuttuu useimmiten. Tarkista sitten "
                    "yhteys uudelleen.")
            else:
                v["virhe"] = (f"Haku ei toimi vielä ({e.koodi}): {e.runko} — "
                              f"{_velho_tunnusrivi()}")
            return velho_julkinen()
        except (OSError, ValueError) as e:
            v["virhe"] = f"Yhteys ei toiminut: {e}"
            return velho_julkinen()
        v["sovellus"]["varmistettu"] = True
        v["viesti"] = "Yhteys toimii ja haku on käytettävissä."

    elif nimi == "pankit":
        v["maa"] = (siisti(str(p.get("maa", ""))) or v["maa"]).upper()[:2]
        v["haku"] = siisti(str(p.get("haku", "")))
        try:
            v["pankit"] = eb_pankkilista(v["maa"])
        except (EBVirhe, OSError, ValueError) as e:
            v["virhe"] = f"Pankkilistaa ei saatu: {e} — {_velho_tunnusrivi()}"

    elif nimi == "valitse":
        haettu = siisti(str(p.get("pankki", "")))
        osuma = next((a for a in v["pankit"] if a.get("name") == haettu), None)
        if osuma is None:
            v["virhe"] = "Pankkia ei löytynyt listalta."
        else:
            v["valinta"] = {"name": osuma.get("name", ""),
                            "country": osuma.get("country", v["maa"]),
                            "psu": _psu_tyypit(osuma), "raaka": osuma}
            v["pankkivaihe"] = "tunnistaudu"
            v["auth"] = {"url": "", "redirect": ""}

    elif nimi == "aloita":
        if not v["valinta"]:
            v["virhe"] = "Valitse ensin pankki."
        else:
            psu = siisti(str(p.get("psu", ""))) or (v["valinta"]["psu"] or ["personal"])[0]
            try:
                cfg = lue_config()
                url, redirect = eb_aloita_valtuutus(cfg, v["valinta"]["raaka"], psu)
                turvakirjoita_json(CONFIG, cfg)
                v["auth"] = {"url": url, "redirect": redirect}
            except EBVirhe as e:
                v["virhe"] = (f"Enable Banking ei hyväksynyt valintaa ({e.koodi}). "
                              "Yleisin syy on väärä tilityyppi — kokeile toista."
                              if e.koodi == 422 else
                              f"Valtuutus ei käynnistynyt ({e.koodi}): {e.runko}")
            except (OSError, ValueError) as e:
                v["virhe"] = f"Valtuutus ei käynnistynyt: {e}"

    elif nimi == "viimeistele":
        koodi = _siivoa_koodi(str(p.get("koodi", "")))
        if not koodi:
            v["virhe"] = ("Liitä koko osoiterivi pankista palanneelta sivulta — "
                          "siinä on kohta code=…")
        else:
            try:
                istunto, tilit = eb_viimeistele_valtuutus(koodi)
                if not tilit:
                    v["virhe"] = ("Istunto syntyi, mutta siinä ei ollut yhtään tiliä. "
                                  "Käy liittämässä tili portaalissa (Link accounts).")
                else:
                    v["istunto"] = istunto
                    v["tilit"] = tilien_ehdotukset(lue_config(),
                                                   v["valinta"]["name"], tilit)
                    v["pankkivaihe"] = "nimet"
            except (EBVirhe, OSError, ValueError) as e:
                v["virhe"] = f"Valtuutus ei valmistunut: {e}"

    elif nimi == "tallenna":
        valinnat = p.get("valinnat") or []
        if not any(x.get("mukaan", True) and siisti(str(x.get("tili", "")))
                   for x in valinnat):
            v["virhe"] = "Anna vähintään yhdelle tilille nimi."
        else:
            cfg = lue_config()
            tulos = tallenna_tilit_nimilla(cfg, v["valinta"]["name"], valinnat, v["istunto"])
            v["viesti"] = (f"{v['valinta']['name']}: {tulos['yhteensa']} tiliä tallennettu"
                           + (f", {tulos['uusia']} uutta" if tulos["uusia"] else "")
                           + (f", {tulos['poistettuja']} vanhentunutta riviä poistettu"
                              if tulos["poistettuja"] else "") + ".")
            _velho_nollaa_pankki()

    elif nimi == "peru_pankki":
        _velho_nollaa_pankki()

    elif nimi == "alusta":
        VELHO.update(_velho_alkutila())

    else:
        v["virhe"] = f"tuntematon toiminto {nimi}"
    return velho_julkinen()


# Selaimesta käynnistetty komento ajetaan tässä prosessissa, ei uutena
# prosessina. Silloin se käyttää jo otettua pääkirjalukkoa eikä joudu
# kilpailemaan siitä itsensä kanssa — kahden käynnistimen mallissa juuri se
# oli päivittäisen käytön ikävin sudenkuoppa.
SELAIN_AJO = {"komento": None, "loki": [], "virhe": ""}
SELAIN_AJO_LUKKO = threading.Lock()


class _Haarukka:
    """Tuloste kahteen paikkaan: konsoliin kuten ennenkin ja selaimen lokiin.

    Komennot kertovat edistymisestään printillä, ja se on niiden ainoa
    käyttöliittymä. Jotta selain näkee saman, stdout haaroitetaan ajon ajaksi —
    konsoli säilyy, koska se on yhä oikea paikka katsoa mitä tapahtui."""

    def __init__(self, konsoli, rivit):
        self.konsoli, self.rivit, self.kesken = konsoli, rivit, ""

    def write(self, teksti):
        self.konsoli.write(teksti)
        self.kesken += teksti
        while "\n" in self.kesken:
            rivi, _, self.kesken = self.kesken.partition("\n")
            self.rivit.append(rivi)
        return len(teksti)

    def flush(self):
        self.konsoli.flush()

    def isatty(self):
        return False  # estää komentoja kysymästä mitään: kukaan ei ole vastaamassa


def _aja_selaimesta(komento):
    """Aja hae tai aja taustasäikeessä ja kerää tuloste selaimen luettavaksi."""
    args = argparse.Namespace(
        palvelu=None, paivia=89, istunto=None, yhdista=None, raaka=False,
        siivoa_alkaen=False, pakota=False, ei_velhoa=True, kk=13, kaikki=False)
    konsoli, rivit = sys.stdout, SELAIN_AJO["loki"]
    sys.stdout = _Haarukka(konsoli, rivit)
    try:
        # "Hae pankkitapahtumat" tarkoittaa käyttäjälle valmista lopputulosta,
        # ei puolikasta: nouto jättää tiedostot inboxiin, ja pelkkä nouto
        # jättäisi tehtäväksi toisen napin painamisen ilman että siitä seuraa
        # mitään uutta päätettävää.
        if komento == "hae":
            cmd_hae(args)
            print()
            cmd_aja(args)
        else:
            cmd_aja(args)
    except SystemExit as e:
        rivit.append(f"Keskeytyi: {e}")
        SELAIN_AJO["virhe"] = str(e)
    except Exception as e:
        rivit.append(f"⚠ {komento} epäonnistui: {e}")
        SELAIN_AJO["virhe"] = str(e)
    finally:
        sys.stdout = konsoli
        with SELAIN_AJO_LUKKO:
            SELAIN_AJO["komento"] = None


def cmd_selaa(args):
    import http.server
    import webbrowser

    portti = args.portti

    class Kasittelija(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(RAPORTIT), **k)

        def handle(self):
            try:
                super().handle()
            except (BrokenPipeError, ConnectionResetError):
                pass  # selain katkaisi pyynnön kesken (esim. sivun automaattipäivitys) — harmiton

        def end_headers(self):
            # raportti muuttuu joka operaatiolla — välimuisti aiheuttaisi vanhentuneita näkymiä
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def log_message(self, *a):
            pass

        def _json(self, obj, koodi=200):
            data = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(koodi)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if "If-Modified-Since" in self.headers:
                del self.headers["If-Modified-Since"]  # aina tuore sivu, ei 304-oikotietä
            if self.path == "/api/ping":
                return self._json({"ok": True})
            # Osoitteessa voi olla ?pankki=… (valtuutuksen uusinta), joten
            # kyselyosa pudotetaan ennen vertailua.
            if self.path.partition("?")[0].rstrip("/") == "/netto":
                sivu = NETTO_SIVU.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(sivu)))
                self.end_headers()
                self.wfile.write(sivu)
                return
            if self.path.partition("?")[0].rstrip("/") == "/velho":
                sivu = VELHO_SIVU.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(sivu)))
                self.end_headers()
                self.wfile.write(sivu)
                return
            if self.path.startswith("/api/loki"):
                alkaen = _kysely_luku(self.path, "alkaen")
                rivit = SELAIN_AJO["loki"]
                return self._json({"ok": True, "rivit": rivit[alkaen:],
                                   "seuraava": len(rivit),
                                   "kaynnissa": SELAIN_AJO["komento"],
                                   "virhe": SELAIN_AJO["virhe"]})
            if self.path in ("/", "/raportti.html"):
                sivu = rakenna_raportit(lue_ledger(), lue_config(), kk=13,
                                        kirjoita_sivu=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(sivu)))
                self.end_headers()
                self.wfile.write(sivu)
                return
            return super().do_GET()

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", 0))
                pyynto = json.loads(self.rfile.read(n) or b"{}")
                cfg = lue_config()
                if self.path == "/api/muutos":
                    kat = siisti(pyynto.get("kategoria", ""))
                    if kat not in cfg["kategoriat"] and not pyynto.get("rivit"):
                        return self._json({"ok": False, "virhe": f"tuntematon kategoria {kat}"})
                    ledger = lue_ledger()
                    idx = {r["id"]: r for r in ledger}
                    rivit_p = pyynto.get("rivit")
                    if rivit_p:
                        n = 0
                        for rp in rivit_p:
                            kat2 = siisti(rp.get("kategoria", ""))
                            r = idx.get(siisti(rp.get("id", "")))
                            if r and kat2 in cfg["kategoriat"]:
                                r["kategoria"] = kat2
                                r["tarkenne"] = siisti(rp.get("tarkenne", "")).lower()
                                r["peruste"] = siisti(rp.get("peruste", "")) or "käsin"
                                n += 1
                        if not n:
                            return self._json({"ok": False, "virhe": "rivejä ei löydy"})
                        kirjoita_ledger(ledger)
                        kirjoita_tarkistettavat(ledger)
                        return self._json({"ok": True, "paivitetty": n})
                    idt = pyynto.get("idt") or [siisti(pyynto.get("id", ""))]
                    tarkenne = siisti(pyynto.get("tarkenne", "")).lower()
                    n = 0
                    for rid in idt:
                        r = idx.get(siisti(rid))
                        if r:
                            r["kategoria"], r["tarkenne"], r["peruste"] = kat, tarkenne, "käsin"
                            n += 1
                    if not n:
                        return self._json({"ok": False, "virhe": "rivejä ei löydy"})
                    kirjoita_ledger(ledger)
                    kirjoita_tarkistettavat(ledger)
                    return self._json({"ok": True, "paivitetty": n})
                if self.path == "/api/epailty":
                    virhe = ratkaise_epailty(siisti(str(pyynto.get("tunnus", ""))),
                                             bool(pyynto.get("lisaa")))
                    return self._json({"ok": not virhe, "virhe": virhe})
                if self.path == "/api/muistiinpano":
                    rid = siisti(str(pyynto.get("id", "")))
                    ledger = lue_ledger()
                    r = {x["id"]: x for x in ledger}.get(rid)
                    if not r:
                        return self._json({"ok": False, "virhe": "riviä ei löydy"})
                    r["muistiinpano"] = siisti(str(pyynto.get("teksti", "")))[:200]
                    kirjoita_ledger(ledger)
                    return self._json({"ok": True, "teksti": r["muistiinpano"]})
                if self.path == "/api/saanto":
                    kat = siisti(pyynto.get("kategoria", ""))
                    malli = normalisoi(pyynto.get("malli", ""))
                    if kat not in cfg["kategoriat"] or not malli:
                        return self._json({"ok": False, "virhe": "puuttuva malli tai kategoria"})
                    tarkenne = siisti(pyynto.get("tarkenne", "")).lower()
                    ehto = siisti(pyynto.get("ehto", ""))
                    poistaen = pyynto.get("poistaen") or []
                    kategoria_full = kat + (f":{tarkenne}" if tarkenne else "")
                    ledger = lue_ledger()
                    vaikutus = saanto_vaikutus(ledger, cfg, malli, kategoria_full,
                                               ehto=ehto, poistaen=poistaen)
                    if pyynto.get("esikatselu"):
                        return self._json({"ok": True, **vaikutus})
                    for p in poistaen:
                        poista_saanto(p.get("malli", ""), p.get("kategoria", ""),
                                      p.get("ehto", ""))
                    lisaa_saanto(malli, kategoria_full, ehto)
                    m_u, m_a = uudelleenluokittele_saantorivit(
                        ledger, cfg,
                        pakota_saannolle=(malli if pyynto.get("pakota") else None))
                    kirjoita_ledger(ledger)
                    kirjoita_tarkistettavat(ledger)
                    return self._json({"ok": True, "muuttui": m_u, "avoimeksi": m_a, **vaikutus})
                if self.path == "/api/vapauta":
                    ledger = lue_ledger()
                    idx = {r["id"]: r for r in ledger}
                    r = idx.get(siisti(pyynto.get("id", "")))
                    if not r:
                        return self._json({"ok": False, "virhe": "riviä ei löydy"})
                    if r.get("peruste", "") not in ("käsin", "oletus"):
                        return self._json({"ok": False,
                                           "virhe": "rivi ei ole käsin/oletus-luokiteltu"})
                    saannot = lue_saannot()
                    u, p2 = luokittele({"saaja": r["saaja"], "selite": r["selite"],
                                        "iban": "", "summa": float(r["summa"])},
                                       saannot, cfg.get("omat_ibanit", []))
                    paa, _, tark = u.partition(":")
                    r["kategoria"] = paa
                    r["tarkenne"] = tark.strip().lower()
                    r["peruste"] = p2 if paa != "TARKISTA" else ""
                    kirjoita_ledger(ledger)
                    kirjoita_tarkistettavat(ledger)
                    return self._json({"ok": True, "kategoria": r["kategoria"],
                                       "tarkenne": r["tarkenne"], "peruste": r["peruste"]})
                if self.path == "/api/saanto-osuma":
                    malli = normalisoi(pyynto.get("malli", ""))
                    if not malli:
                        return self._json({"ok": False, "virhe": "tyhjä malli"})
                    try:
                        osuu, esim = laske_osumat(lue_ledger(), malli,
                                                  siisti(pyynto.get("ehto", "")))
                    except re.error:
                        return self._json({"ok": False, "virhe": "regex-virhe"})
                    return self._json({"ok": True, "osuu": osuu, "esimerkit": esim})
                if self.path == "/api/saanto-poista":
                    malli = siisti(pyynto.get("malli", ""))
                    if not malli:
                        return self._json({"ok": False, "virhe": "tyhjä malli"})
                    n_p = poista_saanto(malli, siisti(pyynto.get("kategoria", "")),
                                        siisti(pyynto.get("ehto", "")))
                    m_u = m_a = 0
                    if n_p:
                        ledger = lue_ledger()
                        m_u, m_a = uudelleenluokittele_saantorivit(
                            ledger, cfg, vain_peruste=f"sääntö: {normalisoi(malli)}")
                        kirjoita_ledger(ledger)
                        kirjoita_tarkistettavat(ledger)
                    return self._json({"ok": bool(n_p), "poistettu": n_p,
                                       "muuttui": m_u, "avoimeksi": m_a,
                                       **({} if n_p else {"virhe": "sääntöä ei löytynyt"})})
                if self.path == "/api/saanto-siirra":
                    malli = siisti(pyynto.get("malli", ""))
                    ok = siirra_saanto(malli, siisti(pyynto.get("kategoria", "")),
                                       siisti(pyynto.get("ehto", "")),
                                       suunta=int(pyynto.get("suunta", -1)),
                                       kohde_sija=pyynto.get("kohde"))
                    m_u = m_a = 0
                    if ok:
                        ledger = lue_ledger()
                        m_u, m_a = uudelleenluokittele_saantorivit(ledger, cfg)
                        kirjoita_ledger(ledger)
                        kirjoita_tarkistettavat(ledger)
                    return self._json({"ok": ok, "muuttui": m_u, "avoimeksi": m_a,
                                       **({} if ok else {"virhe": "siirto ei onnistunut"})})
                if self.path == "/api/olympos":
                    oly = lue_olympos()
                    if "lasna_vk" in pyynto:
                        vk = siisti(str(pyynto.get("lasna_vk", "")))
                        nimi = siisti(str(pyynto.get("lasna_nimi", "")))
                        if vk and nimi:
                            oly.setdefault("lasna", {}).setdefault(vk, {})[nimi] = \
                                1 if pyynto.get("lasna_arvo") else 0
                    if pyynto.get("kirjaus"):
                        k = pyynto["kirjaus"]
                        try:
                            summa = k.get("summa", "")
                            summa = (round(float(summa), 2)
                                     if isinstance(summa, (int, float))
                                     else parsi_summa(str(summa)))
                            date.fromisoformat(siisti(str(k.get("pvm", ""))))
                        except ValueError:
                            return self._json({"ok": False,
                                               "virhe": "summa tai päivä ei kelpaa"})
                        if not siisti(str(k.get("pvm", ""))) or summa == 0:
                            return self._json({"ok": False,
                                               "virhe": "pvm ja nollasta poikkeava summa vaaditaan"})
                        uusi_k = (
                            {"pvm": siisti(str(k.get("pvm", ""))),
                             "kuvaus": siisti(str(k.get("kuvaus", ""))),
                             "maksaja": siisti(str(k.get("maksaja", ""))),
                             "summa": summa,
                             "jako": siisti(str(k.get("jako", "tasan"))) or "tasan",
                             "osallistujat": [siisti(str(x)) for x in (k.get("osallistujat") or [])
                                              if siisti(str(x))]})
                        lista = oly.setdefault("kirjaukset", [])
                        korvaa = siisti(str(pyynto.get("kirjaus_korvaa", "")))
                        if korvaa:
                            # Muutetun kirjauksen tunniste vaihtuisi, ja sama
                            # kulu tulisi uudelle laskulle toiseen kertaan.
                            if oly_on_laskutettu(oly, korvaa):
                                return self._json({"ok": False, "virhe":
                                                   "kirjaus on jo laskutettu"})
                            i = next((i for i, x in enumerate(lista)
                                      if _kirjaus_id(x) == korvaa), None)
                            if i is None:
                                return self._json({"ok": False, "virhe":
                                                   "kirjausta ei löydy — lataa sivu uudelleen"})
                            lista[i] = uusi_k
                        else:
                            lista.append(uusi_k)
                    if pyynto.get("hyvitys"):
                        hv = pyynto["hyvitys"]
                        try:
                            s_kk = float(str(hv.get("summa_kk", "")).replace(",", "."))
                        except ValueError:
                            return self._json({"ok": False, "virhe": "€/kk ei ole luku"})
                        if not siisti(str(hv.get("kuvaus", ""))) or s_kk <= 0:
                            return self._json({"ok": False,
                                               "virhe": "kuvaus ja positiivinen €/kk vaaditaan"})
                        uusi_h = {"kuvaus": siisti(str(hv.get("kuvaus", ""))),
                                  "jasenelta": siisti(str(hv.get("jasenelta", ""))),
                                  "summa_kk": s_kk}
                        try:
                            mx = int(str(hv.get("kk_max", "")).strip() or 0)
                        except ValueError:
                            return self._json({"ok": False, "virhe": "kk ei ole kokonaisluku"})
                        if mx > 0:
                            uusi_h["kk_max"] = mx
                        oly.setdefault("hyvitykset", []).append(uusi_h)
                    if "hyvitys_poista" in pyynto:
                        i = int(pyynto["hyvitys_poista"])
                        if 0 <= i < len(oly.get("hyvitykset", [])):
                            oly["hyvitykset"].pop(i)
                    if pyynto.get("poissulje"):
                        rid = siisti(str(pyynto["poissulje"]))
                        lista = oly.setdefault("poissuljetut", [])
                        if rid and rid not in lista:
                            lista.append(rid)
                    if pyynto.get("ota_mukaan"):
                        rid = siisti(str(pyynto["ota_mukaan"]))
                        oly["poissuljetut"] = [x for x in oly.get("poissuljetut", [])
                                               if str(x) != rid]
                    if "kirjaus_poista" in pyynto:
                        # Tunnisteella eikä järjestysnumerolla: toisessa
                        # välilehdessä tehty muutos siirtäisi numerot, ja
                        # poisto osuisi väärään kirjaukseen.
                        kid = siisti(str(pyynto["kirjaus_poista"]))
                        if oly_on_laskutettu(oly, kid):
                            return self._json({"ok": False, "virhe":
                                               "kirjaus on jo laskutettu — peru ensin "
                                               "kauden sulkeminen, jos se on väärin"})
                        lista = oly.get("kirjaukset", [])
                        i = next((i for i, x in enumerate(lista)
                                  if _kirjaus_id(x) == kid), None)
                        if i is None:
                            return self._json({"ok": False, "virhe":
                                               "kirjausta ei löydy — lataa sivu uudelleen"})
                        lista.pop(i)
                    for kentta in ("viikkojako", "palautustarkenteet"):
                        if kentta in pyynto:
                            oly[kentta] = [siisti(str(x)).lower()
                                           for x in str(pyynto[kentta]).split(",") if siisti(str(x))]
                    if pyynto.get("laskun_loppu"):
                        try:
                            l_d = date.fromisoformat(siisti(str(pyynto["laskun_loppu"])))
                        except ValueError:
                            return self._json({"ok": False, "virhe": "päivä ei kelpaa"})
                        if l_d.isoformat() > _oly_viimeinen_pvm(lue_ledger()):
                            return self._json({"ok": False, "virhe":
                                               "kausi ei voi päättyä tulevaisuuteen"})
                        if l_d.isoformat() <= oly_avoin_alku(oly):
                            return self._json({"ok": False, "virhe":
                                               "kausi ei voi päättyä ennen alkuaan"})
                        oly["laskun_loppu"] = {"loppu": l_d.isoformat(),
                                               "asetettu": date.today().isoformat()}
                        oly["nayta_alku"] = oly["nayta_loppu"] = ""
                    if pyynto.get("tili_nimi"):
                        for j in oly.get("jasenet", []):
                            if j.get("nimi") == pyynto["tili_nimi"]:
                                j["tili"] = siisti(str(pyynto.get("tili", "")))
                    if "otsikko" in pyynto:
                        oly["otsikko"] = siisti(str(pyynto.get("otsikko", "")))
                    if "kategoria" in pyynto and pyynto.get("kategoria") != "__uusi__":
                        oly["kategoria"] = siisti(str(pyynto.get("kategoria", "")))
                    if "nayta_alku" in pyynto or "nayta_loppu" in pyynto:
                        n_a = siisti(str(pyynto.get("nayta_alku", "")))
                        oly["nayta_alku"] = kausi_alku_rajaksi(n_a) if n_a else ""
                        oly["nayta_loppu"] = siisti(str(pyynto.get("nayta_loppu", "")))
                    if pyynto.get("tasattu"):
                        oly["tasattu"] = siisti(str(pyynto["tasattu"]))
                        oly["nayta_alku"] = oly["nayta_loppu"] = ""
                    viesti = ""
                    if pyynto.get("sulje_kausi"):
                        sk = pyynto["sulje_kausi"]
                        try:
                            s_a = siisti(str(sk.get("alku", "")))
                            if s_a and s_a > siisti(str(sk.get("loppu", ""))):
                                return self._json({"ok": False, "virhe":
                                    "kauden alku on loppua myöhemmin"})
                            kausi = oly_sulje_kausi(
                                lue_ledger(), oly, siisti(str(sk.get("loppu", ""))),
                                kausi_alku_rajaksi(s_a) if s_a else "",
                                laskuta=bool(sk.get("laskuta", True)))
                        except ValueError:
                            return self._json({"ok": False,
                                               "virhe": "kauden päivämäärä ei kelpaa"})
                        n = len(kausi["saatavat"])
                        viesti = (f"kausi {kausi_alku_nayton(kausi['alku'])} → "
                                  f"{kausi['loppu']} suljettu"
                                  + (f", saatavia {n} jäsenellä ✓" if n
                                     else " ilman saatavia ✓"))
                    if pyynto.get("avaa_kausi"):
                        avattu = oly_avaa_kausi(oly)
                        if not avattu:
                            return self._json({"ok": False,
                                               "virhe": "ei suljettuja kausia"})
                        viesti = f"kausi {avattu.get('loppu', '')} avattu uudelleen ✓"
                    kirjoita_olympos(oly)
                    return self._json({"ok": True, "viesti": viesti})
                if self.path == "/api/kategoria":
                    nimi = siisti(pyynto.get("nimi", ""))
                    if not nimi:
                        return self._json({"ok": False, "virhe": "tyhjä nimi"})
                    if nimi not in cfg["kategoriat"]:
                        cfg["kategoriat"][nimi] = siisti(pyynto.get("tyyppi", "")) or "meno"
                        turvakirjoita_json(CONFIG, cfg)
                    return self._json({"ok": True})
                if self.path == "/api/kategoria-poista":
                    nimi = siisti(pyynto.get("nimi", ""))
                    korvaava = siisti(pyynto.get("korvaava", ""))
                    if nimi not in cfg["kategoriat"]:
                        return self._json({"ok": False, "virhe": "tuntematon kategoria"})
                    saantoja = sum(1 for s in lue_saannot_raaka()
                                   if siisti(s["kategoria"]).partition(":")[0] == nimi)
                    if saantoja:
                        return self._json({"ok": False, "virhe":
                                           f"{saantoja} sääntöä osoittaa kategoriaan '{nimi}' — "
                                           "poista tai muokkaa ne ensin (säännöt-välilehti)"})
                    ledger = lue_ledger()
                    osuvat = [r for r in ledger if r["kategoria"] == nimi]
                    if osuvat and not korvaava:
                        return self._json({"ok": False, "tarvitaan_korvaava": True,
                                           "rivit": len(osuvat)})
                    siirretty = 0
                    if osuvat:
                        if korvaava.upper() == "TARKISTA":
                            for r in osuvat:
                                r["kategoria"], r["tarkenne"], r["peruste"] = "TARKISTA", "", ""
                                siirretty += 1
                        else:
                            kat2, _, tark2 = korvaava.partition(":")
                            kat2 = siisti(kat2)
                            if kat2 not in cfg["kategoriat"] or kat2 == nimi:
                                return self._json({"ok": False,
                                                   "virhe": f"tuntematon korvaava kategoria '{kat2}'"})
                            for r in osuvat:
                                r["kategoria"], r["tarkenne"], r["peruste"] = kat2, siisti(tark2).lower(), "käsin"
                                siirretty += 1
                        kirjoita_ledger(ledger)
                        kirjoita_tarkistettavat(ledger)
                    del cfg["kategoriat"][nimi]
                    turvakirjoita_json(CONFIG, cfg)
                    return self._json({"ok": True, "siirretty": siirretty})
                if self.path in ("/api/tasmayta", "/api/ankkuroi"):
                    tilit = ((cfg.get("pankkihaku") or {}).get("tilit") or [])
                    try:
                        t = tilit[int(pyynto.get("idx"))]
                    except (TypeError, ValueError, IndexError):
                        return self._json({"ok": False, "virhe": "tuntematon tili"})
                    aid = str(t.get("account_id", ""))
                    if self.path == "/api/tasmayta":
                        # Yksi haku, yksi tili, käyttäjän pyynnöstä.
                        try:
                            virhe = _hae_saldo(aid, t.get("tili", ""))
                        except (EBVirhe, OSError, ValueError) as e:
                            virhe = str(e)
                        if virhe:
                            return self._json({"ok": False,
                                               "virhe": f"saldoa ei saatu: {virhe}"})
                        return self._json(tasmayta(lue_ledger(), cfg, aid))
                    return self._json(ankkuroi(lue_ledger(), cfg, aid))
                if self.path == "/api/velho":
                    with VELHO_LUKKO:
                        # Sivu piirtää aina koko tilan, joten sen on saatava
                        # koko tila myös silloin kun toiminto kaatuu.
                        try:
                            return self._json(velho_toiminto(
                                siisti(str(pyynto.get("toiminto", ""))), pyynto))
                        except Exception as e:
                            VELHO["virhe"] = f"Toiminto epäonnistui: {e}"
                            return self._json(velho_julkinen())
                if self.path == "/api/netto":
                    return self._json(netto_toiminto(
                        siisti(str(pyynto.get("toiminto", ""))), pyynto))
                if self.path == "/api/komento":
                    komento = siisti(pyynto.get("komento", ""))
                    if komento not in ("hae", "aja"):
                        return self._json({"ok": False, "virhe": f"tuntematon komento {komento}"})
                    with SELAIN_AJO_LUKKO:
                        if SELAIN_AJO["komento"]:
                            return self._json({"ok": False,
                                               "virhe": f"{SELAIN_AJO['komento']} on jo käynnissä"})
                        SELAIN_AJO.update(komento=komento, loki=[], virhe="")
                    saie = threading.Thread(target=_aja_selaimesta, args=(komento,),
                                            daemon=True)
                    saie.start()
                    return self._json({"ok": True, "komento": komento})
                if self.path == "/api/budjetti":
                    kat = siisti(str(pyynto.get("kategoria", "")))
                    if kat:
                        kuu = siisti(str(pyynto.get("kuukausi", "")))
                        if pyynto.get("poista"):
                            poista_raami(kat, kuu or None)
                            _raportti_vanheni()
                            return self._json({"ok": True})
                        raaka = pyynto.get("raami", "")
                        try:
                            # Selain lähettää luvun, käsin kirjoitettu voi olla
                            # "350" tai "1 200,50" — molemmat kelpaavat.
                            summa = (round(float(raaka), 2)
                                     if isinstance(raaka, (int, float))
                                     else parsi_summa(str(raaka)))
                        except (ValueError, TypeError):
                            return self._json({"ok": False,
                                               "virhe": "raami ei ole luku"})
                        if summa < 0:
                            return self._json({"ok": False,
                                               "virhe": "raami ei voi olla negatiivinen"})
                        aseta_raami(kat, summa, kuu or None)
                        _raportti_vanheni()
                        return self._json({"ok": True})
                    cfg = lue_config()
                    ledger = lue_ledger()
                    kuukaudet, taulu, _t, _m = koosta(ledger, cfg)
                    rivit, taydet = budjettiehdotus(taulu, kuukaudet, cfg["kategoriat"])
                    if not rivit:
                        return self._json({"ok": False, "virhe":
                            "Tarvitaan vähintään kaksi täyttä kuukautta ennen "
                            "raamiehdotusta."})
                    kirjoita_budjetti(rivit)
                    _raportti_vanheni()
                    return self._json({"ok": True, "n": len(rivit),
                                       "kuukausia": len(taydet)})
                return self._json({"ok": False, "virhe": "tuntematon polku"}, 404)
            except Exception as e:
                return self._json({"ok": False, "virhe": str(e)}, 500)

    cfg0 = lue_config()
    ledger0 = lue_ledger()
    n_rev = _korjaa_revolut_selitteet(ledger0)
    if n_rev:
        m_u, m_a = uudelleenluokittele_saantorivit(ledger0, cfg0)
        print(f"Korjattu Revolut-selitteet {n_rev} riviltä; {m_u} luokiteltu uudelleen "
              f"({m_a} palasi avoimeksi).")
    n_per = taydenna_perusteet(ledger0, cfg0)
    if n_per:
        print(f"Täydennetty luokitteluperuste {n_per} riville.")
    if n_rev or n_per:
        kirjoita_ledger(ledger0)
        kirjoita_tarkistettavat(ledger0)
    rakenna_raportit(ledger0, cfg0, kk=13)
    sivu = "velho" if getattr(args, "avaa", "raportti") == "velho" else "raportti.html"
    osoite = f"http://127.0.0.1:{portti}/{sivu}"
    print(f"Selaa-tila {VERSIO}: {osoite}  (muutokset tallentuvat heti pääkirjaan; Ctrl-C lopettaa)")
    try:
        webbrowser.open(osoite)
    except Exception:
        pass
    global SELAA_KAYNNISSA
    SELAA_KAYNNISSA = True
    try:
        with http.server.ThreadingHTTPServer(("127.0.0.1", portti), Kasittelija) as srv:
            srv.serve_forever()
    except KeyboardInterrupt:
        print("\nSuljetaan\u2026")
        SELAA_KAYNNISSA = False
        with _raportti_lukko:
            odottaa = _raportti_ajastin is not None and _raportti_ajastin.is_alive()
            if odottaa:
                _raportti_ajastin.cancel()
        if odottaa:
            _kirjoita_raportti_taustalla()  # viimeisin muutos myös levylle


def main():
    p = argparse.ArgumentParser(description="Kevyt henkilökohtainen rahaputki")
    ala = p.add_subparsers(dest="komento", required=True)
    aj = ala.add_parser("aja", help="lue inbox/, luokittele, raportoi")
    aj.add_argument("--siivoa-alkaen", action="store_true", dest="siivoa_alkaen",
                    help="poista pääkirjasta alkupäivää vanhemmat rivit (muuten vain varoitetaan)")
    p.add_argument("--pakota", action="store_true",
                   help="ohita toisen koneen lukko (vain jos olet varma ettei ajo ole kesken)")
    pv = ala.add_parser("pankkihaku",
                        help="ohjattu käyttöönotto: Enable Banking -sovellus, avain ja pankit")
    pv.add_argument("--uusi-sovellus", action="store_true", dest="uusi_sovellus",
                    help="kysy tunnukset uudelleen, vaikka ne olisi jo tallennettu")
    pv.add_argument("--paivia", type=int, default=89,
                    help="montako päivää historiaa lopuksi noudetaan (oletus 89)")
    h = ala.add_parser("hae", help="nouda tilitapahtumat pankkirajapinnasta inboxiin")
    h.add_argument("--palvelu", choices=["mock", "gocardless", "enablebanking"])
    h.add_argument("--paivia", type=int, default=89,
                   help="montako päivää historiaa noudetaan (oletus 89)")
    h.add_argument("--istunto", metavar="SESSION_ID",
                   help="listaa olemassa olevan EB-istunnon tilit ja uid:t")
    h.add_argument("--yhdista", metavar="PANKKI",
                   help="Enable Banking: valtuuta pankki ja tallenna tilit (sandboxissa: mock)")
    h.add_argument("--saldot", action="store_true",
                   help="hae myös tilien saldot täsmäytystä varten (yksi lisähaku "
                        "per tili pankin neljän vuorokausihaun budjetista)")
    h.add_argument("--raaka", action="store_true",
                   help="tallenna pankin täydet raakavastaukset tiedostoon (data/raaka/) diagnoosia varten")
    o = ala.add_parser("opi", help="lue täytetty tarkistettavat.csv")
    o.add_argument("--oletus", help="niputa loput luokittelemattomat tähän kategoriaan (esim. Henkilömaksut)")
    r = ala.add_parser("raportti", help="rakenna raportit uudelleen")
    r.add_argument("--kk", type=int, default=13, help="montako kuukautta (oletus 13)")
    r.add_argument("--kaikki", action="store_true", help="kaikki kuukaudet")
    ala.add_parser("budjetti-ehdotus", help="ehdota raamit toteuman mediaanista")
    ala.add_parser("tarkista-kortit", help="täsmäytä korttilaskujen maksut vs. tuodut korttirivit")
    ala.add_parser("siivoa-kopiot", help="poista tiedostokopioista ((1).pdf) kahteen kertaan tuodut rivit")
    ala.add_parser("luokittele", help="aja säännöt uudelleen koko pääkirjalle (saannot.csv:n käsimuokkauksen jälkeen)")
    s = ala.add_parser("selaa", help="avaa raportti muokattavana selaimessa (paikallinen palvelin)")
    s.add_argument("--portti", type=int, default=8765)
    s.add_argument("--avaa", choices=["raportti", "velho"], default="raportti",
                   help="kumpi sivu avataan selaimeen (oletus: raportti)")
    k = ala.add_parser("kurkista", help="näytä miten CSV tulkittaisiin")
    k.add_argument("tiedosto")
    n = ala.add_parser("netto", help="netto-omaisuuden snapshot Google Sheets -taulukkoon "
                                     "(näyttää rivin ja kysyy ennen kirjoitusta)")
    n.add_argument("--kuiva", action="store_true", help="näytä rivi, älä kirjoita")
    n.add_argument("--testi", action="store_true",
                   help="käytä testitaulukkoa (netto.sheet_id_testi)")
    n.add_argument("--saldot", action="store_true",
                   help="hae ensin tilien saldot pankista (yksi haku per tili)")
    n.add_argument("--aseta", action="append", metavar="SARAKE=ARVO",
                   help='käsin täytettävä arvo, esim. --aseta "Rahastot Seligson=1234,56"')
    args = p.parse_args()
    # Käynnistys koskee tietokansiota ensimmäistä kertaa: kansiot, config ja
    # lukko. Pilvikansiossa juuri se on hitain hetki, ja siihen asti ruudulla
    # ei ole mitään. Vahti kertoo, mitä odotetaan, jos odotus venyy.
    vahti = _hidas_vahti(f"\u23f3 Odotetaan tietokansiota: {DATAJUURI}\n"
                         "   Pilvikansio hakee tiedostoja \u2014 t\u00e4m\u00e4 ei ole jumi. "
                         "Anna sille hetki.")
    with ExitStack() as pino:
        with vahti:
            varmista_aloitus()
            pino.enter_context(paakirjalukko(args.komento,
                                             getattr(args, "pakota", False)))
        {"aja": cmd_aja, "hae": cmd_hae, "opi": cmd_opi, "raportti": cmd_raportti,
         "pankkihaku": cmd_pankkihaku,
         "budjetti-ehdotus": cmd_budjetti, "kurkista": cmd_kurkista,
         "selaa": cmd_selaa, "tarkista-kortit": cmd_tarkista_kortit,
         "siivoa-kopiot": cmd_siivoa_kopiot, "netto": cmd_netto,
         "luokittele": cmd_luokittele}[args.komento](args)


if __name__ == "__main__":
    _varmista_python()
    _siisti_konsoli()
    try:
        main()
    except KeyboardInterrupt:
        # Ctrl-C on käyttäjän tapa lopettaa, ei virhe. Traceback näyttäisi
        # siltä kuin jokin olisi mennyt rikki — eikä mikään mennyt.
        print("\nKeskeytetty.")
        sys.exit(130)
