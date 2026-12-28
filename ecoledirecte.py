"""Lecture de l'emploi du temps et des notes École Directe (et de RIEN d'autre).

- Ton identifiant, ton mot de passe et la réponse à la question de sécurité sont rangés
  dans le Trousseau du Mac (service « jarvis-ecoledirecte »), jamais dans un fichier.
- Jarvis lit seulement l'emploi du temps et les notes :
  pas les messages, pas les devoirs, et il n'écrit jamais rien sur École Directe.
- École Directe n'a pas d'accès officiel : on utilise celui de son site, qui peut changer.

Configuration (une seule fois) :  python3 jarvis.py ecoledirecte
"""

import base64
import configparser
import datetime
import getpass
import json
from pathlib import Path

import keyring

DOSSIER = Path(__file__).resolve().parent
SERVICE = "jarvis-ecoledirecte"
BASE = "https://api.ecoledirecte.com/v3"
ENTETES = {"Origin": "https://www.ecoledirecte.com", "Referer": "https://www.ecoledirecte.com/"}

_config = configparser.ConfigParser(interpolation=None)
_config.read(DOSSIER / "config.ini", encoding="utf-8")
VERSION = _config.get("jarvis", "ecoledirecte_version", fallback="4.100.6").strip() or "4.100.6"

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]

MESSAGES_CODES = {
    505: "identifiant ou mot de passe refusé par École Directe",
    517: "École Directe a changé de version : il faut mettre à jour ecoledirecte_version dans config.ini",
    535: "École Directe est indisponible pour ton établissement (vacances ?)",
}


class ErreurEcoleDirecte(Exception):
    pass


class QuestionDeSecurite(ErreurEcoleDirecte):
    """École Directe demande la question de sécurité : il faut refaire la configuration."""


# --- Trousseau -------------------------------------------------------------------

def _lire(cle):
    return keyring.get_password(SERVICE, cle)


def _ecrire(cle, valeur):
    keyring.set_password(SERVICE, cle, valeur)


def est_configure():
    return bool(_lire("identifiant") and _lire("motdepasse"))


# --- Connexion -------------------------------------------------------------------

class Connexion:
    def __init__(self):
        from curl_cffi import requests  # imite Chrome : École Directe bloque les autres
        self.session = requests.Session(impersonate="chrome131")
        self.jeton = ""
        self.jeton_2fa = ""
        self.eleve_id = None

    def _appeler(self, chemin, donnees, entetes=None):
        tous = dict(ENTETES)
        if self.jeton:
            tous["X-Token"] = self.jeton
        if self.jeton_2fa:
            tous["2FA-Token"] = self.jeton_2fa
        tous.update(entetes or {})
        separateur = "&" if "?" in chemin else "?"
        reponse = self.session.post(f"{BASE}/{chemin}{separateur}v={VERSION}", headers=tous,
                                    data={"data": json.dumps(donnees)}, timeout=20)
        if reponse.status_code != 200:
            raise ErreurEcoleDirecte(f"École Directe a répondu {reponse.status_code}")
        corps = reponse.json()
        if corps.get("token"):
            self.jeton = corps["token"]
        if reponse.headers.get("2fa-token"):
            self.jeton_2fa = reponse.headers["2fa-token"]
        if reponse.headers.get("x-token"):
            self.jeton = self.jeton or reponse.headers["x-token"]
        return corps

    def se_connecter(self, identifiant, motdepasse, fa):
        # 1. Jeton « GTK » demandé par École Directe avant chaque connexion
        self.session.get(f"{BASE}/login.awp?gtk=1&v={VERSION}", headers=ENTETES, timeout=20)
        gtk = self.session.cookies.get("GTK")
        if not gtk:
            raise ErreurEcoleDirecte("École Directe n'a pas donné de jeton de connexion")
        # 2. Connexion
        corps = self._appeler("login.awp", {
            "identifiant": identifiant, "motdepasse": motdepasse,
            "isReLogin": False, "uuid": "", "fa": fa,
        }, {"X-GTK": gtk})
        code = corps.get("code")
        if code == 250:
            raise QuestionDeSecurite("École Directe demande la question de sécurité")
        if code != 200:
            raise ErreurEcoleDirecte(MESSAGES_CODES.get(code, f"erreur École Directe {code} : "
                                                              f"{corps.get('message', '')}"))
        comptes = corps.get("data", {}).get("accounts", [])
        if not comptes:
            raise ErreurEcoleDirecte("aucun compte trouvé")
        compte = next((c for c in comptes if c.get("main")), comptes[0])
        if compte.get("typeCompte") == "E":
            self.eleve_id = compte["id"]
        else:  # compte parent : on prend le premier enfant
            eleves = compte.get("profile", {}).get("eleves", [])
            if not eleves:
                raise ErreurEcoleDirecte("ce compte n'est pas un compte élève")
            self.eleve_id = eleves[0]["id"]

    def question_de_securite(self):
        corps = self._appeler("connexion/doubleauth.awp?verbe=get", {})
        donnees = corps.get("data", {})
        decoder = lambda t: base64.b64decode(t).decode("utf-8")
        return decoder(donnees["question"]), [decoder(p) for p in donnees["propositions"]]

    def repondre(self, choix):
        corps = self._appeler("connexion/doubleauth.awp?verbe=post",
                              {"choix": base64.b64encode(choix.encode("utf-8")).decode()})
        donnees = corps.get("data", {})
        if not donnees.get("cn"):
            raise ErreurEcoleDirecte("réponse à la question de sécurité refusée")
        return [{"cn": donnees["cn"], "cv": donnees["cv"], "uniq": False}]

    def emploi_du_temps(self, debut, fin):
        corps = self._appeler(f"E/{self.eleve_id}/emploidutemps.awp?verbe=get", {
            "dateDebut": debut.isoformat(), "dateFin": fin.isoformat(), "avecTrous": False,
        })
        if corps.get("code") != 200:
            raise ErreurEcoleDirecte(MESSAGES_CODES.get(corps.get("code"),
                                                        f"erreur École Directe {corps.get('code')}"))
        return corps.get("data") or []


    def notes(self):
        corps = self._appeler(f"eleves/{self.eleve_id}/notes.awp?verbe=get", {"anneeScolaire": ""})
        if corps.get("code") != 200:
            raise ErreurEcoleDirecte(MESSAGES_CODES.get(corps.get("code"),
                                                        f"erreur École Directe {corps.get('code')}"))
        return corps.get("data") or {}


def _connexion_enregistree():
    if not est_configure():
        raise ErreurEcoleDirecte("École Directe n'est pas configuré (python3 jarvis.py ecoledirecte)")
    connexion = Connexion()
    connexion.se_connecter(_lire("identifiant"), _lire("motdepasse"), json.loads(_lire("fa") or "[]"))
    return connexion


# --- Ce que Jarvis utilise ----------------------------------------------------------

def _heure(date_texte):
    return datetime.datetime.strptime(date_texte, "%Y-%m-%d %H:%M")


def _h(moment):
    """8 h 00 -> « 8 h », 8 h 05 -> « 8 h 05 » (plus naturel à l'oral)."""
    return f"{moment.hour} h {moment.minute:02d}" if moment.minute else f"{moment.hour} h"


def _cours_simple(cours):
    """Garde seulement ce qui sert, et des textes courts (règle n° 3 : ce sont des données)."""
    debut, fin = _heure(cours["start_date"]), _heure(cours["end_date"])
    court = lambda t: str(t or "").strip()[:60]
    return {
        "matiere": court(cours.get("matiere") or cours.get("text")),
        "debut": _h(debut),
        "fin": _h(fin),
        "jour": f"{JOURS[debut.weekday()]} {debut.day} {MOIS[debut.month - 1]}",
        "salle": court(cours.get("salle")),
        "prof": court(cours.get("prof")),
        "modifie": bool(cours.get("isModifie")),
    }


def situation(maintenant=None):
    """Le cours en cours, le prochain cours, et le reste de la journée."""
    maintenant = maintenant or datetime.datetime.now()
    connexion = _connexion_enregistree()
    tous = connexion.emploi_du_temps(maintenant.date(), maintenant.date() + datetime.timedelta(days=21))
    # Les vacances et jours fériés arrivent comme des « créneaux » sans matière : on les ignore.
    tous = [c for c in tous if str(c.get("matiere") or "").strip()
            and str(c.get("typeCours") or "").upper() not in ("CONGE", "CONGES", "FERIE")]
    cours = sorted((c for c in tous if not c.get("isAnnule") and c.get("start_date")),
                   key=lambda c: c["start_date"])
    annules_aujourdhui = [_cours_simple(c) for c in tous if c.get("isAnnule") and c.get("start_date")
                          and _heure(c["start_date"]).date() == maintenant.date()
                          and _heure(c["start_date"]) > maintenant]
    en_cours = next((c for c in cours if _heure(c["start_date"]) <= maintenant < _heure(c["end_date"])), None)
    a_venir = [c for c in cours if _heure(c["start_date"]) > maintenant]
    reste_aujourdhui = [c for c in a_venir if _heure(c["start_date"]).date() == maintenant.date()]
    prochain = a_venir[0] if a_venir else None
    jour_suivant = _heure(prochain["start_date"]).date() if prochain else None
    journee = [dict(_cours_simple(c), annule=bool(c.get("isAnnule"))) for c in sorted(
        (c for c in tous if c.get("start_date") and _heure(c["start_date"]).date() == jour_suivant),
        key=lambda c: c["start_date"])] if jour_suivant else []
    return {
        "journee_du_prochain_cours": journee,
        "cours_en_cours": _cours_simple(en_cours) if en_cours else None,
        "prochain_cours": _cours_simple(prochain) if prochain else None,
        "prochain_cours_est_aujourdhui": bool(reste_aujourdhui),
        "nombre_de_cours_restants_aujourdhui": len(reste_aujourdhui),
        "fin_des_cours_aujourdhui": _cours_simple(reste_aujourdhui[-1])["fin"] if reste_aujourdhui else None,
        "cours_annules_aujourdhui": annules_aujourdhui,
    }


# --- Configuration (dans le Terminal) ------------------------------------------------

def configurer():
    print("Configuration d'École Directe pour Jarvis.")
    print("Ton identifiant et ton mot de passe seront rangés dans le Trousseau de ton Mac.")
    print("Jarvis ne lira que ton emploi du temps.\n")
    identifiant = input("Identifiant École Directe : ").strip()
    motdepasse = getpass.getpass("Mot de passe (il ne s'affiche pas quand tu tapes) : ")
    connexion = Connexion()
    fa = json.loads(_lire("fa") or "[]") if _lire("identifiant") == identifiant else []
    try:
        connexion.se_connecter(identifiant, motdepasse, fa)
    except QuestionDeSecurite:
        question, propositions = connexion.question_de_securite()
        print(f"\nQuestion de sécurité d'École Directe : {question}")
        for numero, proposition in enumerate(propositions, 1):
            print(f"  {numero}. {proposition}")
        while True:
            choix = input("Ton choix (numéro) : ").strip()
            if choix.isdigit() and 1 <= int(choix) <= len(propositions):
                break
        fa = connexion.repondre(propositions[int(choix) - 1])
        connexion = Connexion()
        connexion.se_connecter(identifiant, motdepasse, fa)
    _ecrire("identifiant", identifiant)
    _ecrire("motdepasse", motdepasse)
    _ecrire("fa", json.dumps(fa))
    print("\nConnexion réussie, c'est enregistré dans le Trousseau.")
    infos = situation()
    print("Test de l'emploi du temps :")
    print(json.dumps(infos, ensure_ascii=False, indent=2))


# --- Notes -----------------------------------------------------------------------------

def _nombre(texte):
    try:
        return float(str(texte).replace(",", ".").strip())
    except ValueError:
        return None


def _virgule(nombre, decimales=2):
    """16.666 -> « 16,67 » (écriture française)."""
    if nombre is None:
        return None
    texte = f"{nombre:.{decimales}f}".rstrip("0").rstrip(".")
    return texte.replace(".", ",")


def notes_brutes():
    return _connexion_enregistree().notes()


def _periode_actuelle(donnees, aujourd_hui):
    """Le trimestre ou semestre en cours (pas les « relevés » intermédiaires)."""
    periodes = [p for p in donnees.get("periodes", []) if len(str(p.get("idPeriode", ""))) <= 4]
    for p in periodes:
        debut, fin = str(p.get("dateDebut", "")), str(p.get("dateFin", ""))
        if debut and fin and debut <= aujourd_hui.isoformat() <= fin:
            return p
    ouvertes = [p for p in periodes if not p.get("cloture")]
    return (ouvertes or periodes or [None])[0]


NOMS_MATIERES = {"mathematiques": "maths", "svt": "SVT", "ses": "SES", "eps": "sport", "histgeo": "histoire-géo",
                 "physchimie": "physique-chimie", "lv1anglais": "anglais", "lv2espagnol": "espagnol",
                 "scnumtechno": "SNT", "francais": "français"}


def nom_matiere(texte):
    """« MATHEMATIQUES » -> « maths », « S.V.T. » -> « SVT » : comme on le dit."""
    import unicodedata
    texte = str(texte or "").strip()[:60]
    cle = "".join(c for c in unicodedata.normalize("NFD", texte.lower())
                  if c.isalnum() and unicodedata.category(c) != "Mn")
    return NOMS_MATIERES.get(cle, texte.capitalize())


def note_courte(n):
    """Une note, en données courtes et sûres (règle n° 3 : ce sont des informations)."""
    court = lambda t: str(t or "").strip()[:60]
    valeur = str(n.get("valeur", "")).strip()
    sur = str(n.get("noteSur", "20")).strip()
    return {
        "id": str(n.get("id")),
        "matiere": nom_matiere(n.get("libelleMatiere")),
        "devoir": court(n.get("devoir")),
        "note": f"{valeur}/{sur}" if _nombre(valeur) is not None else valeur,
        "coef": court(n.get("coef")),
        "moyenne_classe": court(n.get("moyenneClasse")).replace(".", ","),
        "date": court(n.get("date")),
        "saisie": court(n.get("dateSaisie")),
        "compte_pas": bool(n.get("nonSignificatif")),
    }


def _simple(texte):
    import unicodedata
    texte = unicodedata.normalize("NFD", str(texte).lower())
    return "".join(c for c in texte if c.isalnum() and unicodedata.category(c) != "Mn")


# Comment on dit une matière à l'oral → morceau de son nom dans École Directe.
SURNOMS_MATIERES = {"math": "math", "histoire": "hist", "geo": "geo", "physique": "phys", "chimie": "phys",
                    "pc": "phys", "svt": "svt", "science": "svt", "ses": "ses", "eco": "ses", "sport": "eps",
                    "eps": "eps", "snt": "scnum", "numerique": "scnum", "anglais": "angl", "espagnol": "espa",
                    "francais": "fran", "philo": "philo", "techno": "techno"}


def resume_notes(matiere="", donnees=None, aujourd_hui=None):
    """Moyennes de la période en cours (toi et la classe) et dernières notes."""
    aujourd_hui = aujourd_hui or datetime.date.today()
    donnees = donnees or notes_brutes()
    periode = _periode_actuelle(donnees, aujourd_hui)
    if periode is None:
        return {"erreur": "aucune période de notes trouvée"}
    cherche = _simple(matiere)
    cherche = next((v for k, v in SURNOMS_MATIERES.items() if cherche.startswith(k)), cherche[:4])
    correspond = lambda nom: not cherche or cherche in _simple(nom)
    ensemble = periode.get("ensembleMatieres", {})
    matieres, total, coefs, total_classe, coefs_classe = [], 0.0, 0.0, 0.0, 0.0
    for d in ensemble.get("disciplines", []):
        if d.get("groupeMatiere") or d.get("sousMatiere"):
            continue
        moyenne = _nombre(d.get("moyenne"))
        if moyenne is not None:
            coef = _nombre(d.get("coef")) or 1.0
            total, coefs = total + moyenne * coef, coefs + coef
            classe = _nombre(d.get("moyenneClasse"))
            if classe is not None:
                total_classe, coefs_classe = total_classe + classe * coef, coefs_classe + coef
        if correspond(str(d.get("discipline", ""))):
            matieres.append({"matiere": nom_matiere(d.get("discipline", "")),
                             "ta_moyenne": _virgule(moyenne),
                             "moyenne_classe": _virgule(_nombre(d.get("moyenneClasse")))})
    # La « moyenneGenerale » envoyée par École Directe est fausse (5 ou 8 alors que les matières donnent
    # environ 14) : Jarvis la calcule lui-même, avec les coefficients des matières.
    generale = round(total / coefs, 2) if coefs else None
    generale_classe = round(total_classe / coefs_classe, 2) if coefs_classe else None
    notes = [n for n in donnees.get("notes", []) if n.get("codePeriode") == periode.get("idPeriode")
             and correspond(str(n.get("libelleMatiere", "")))]
    notes.sort(key=lambda n: str(n.get("dateSaisie") or n.get("date")), reverse=True)
    resultat = {
        "periode": str(periode.get("periode", "")).strip(),
        "moyennes": matieres or "aucune matière trouvée",
        "dernieres_notes": [{k: v for k, v in note_courte(n).items() if k not in ("id", "saisie")}
                            for n in notes[:8]],
    }
    if not cherche:
        resultat["moyenne_generale"] = _virgule(generale)
        resultat["moyenne_generale_classe"] = _virgule(generale_classe)
        resultat["moyenne_generale_calcul"] = "calculée par Jarvis à partir des moyennes de toutes les matières"
    return resultat


def cours_du_jour(jour):
    """Tous les cours d'une journée (pour « qu'est-ce que j'ai demain ? »)."""
    connexion = _connexion_enregistree()
    tous = connexion.emploi_du_temps(jour, jour)
    cours = sorted((c for c in tous if str(c.get("matiere") or "").strip() and c.get("start_date")
                    and str(c.get("typeCours") or "").upper() not in ("CONGE", "CONGES", "FERIE")),
                   key=lambda c: c["start_date"])
    return {
        "jour": f"{JOURS[jour.weekday()]} {jour.day} {MOIS[jour.month - 1]}",
        "cours": [dict(_cours_simple(c), annule=bool(c.get("isAnnule"))) for c in cours] or "aucun cours",
    }


# --- Alerte « nouvelle note » -------------------------------------------------------------

class VeilleurNotes:
    """Regarde les notes toutes les deux heures (de 7 h à 21 h) et annonce les nouvelles.

    Seuls les numéros des notes déjà vues sont gardés, dans .notes_vues (pas les notes elles-mêmes).
    """

    FICHIER = DOSSIER / ".notes_vues"

    def __init__(self, annoncer, montrer=None, est_occupe=None, humeur=None):
        self.annoncer, self.montrer, self.humeur = annoncer, montrer, humeur
        self.est_occupe = est_occupe or (lambda: False)

    def demarrer(self):
        import threading
        threading.Thread(target=self._tourner, daemon=True).start()

    def _tourner(self):
        import time
        time.sleep(120)  # on laisse passer le récap
        while True:
            if 7 <= datetime.datetime.now().hour < 21 and est_configure():
                try:
                    self.verifier()
                except Exception as e:
                    print(f"(notes : {type(e).__name__} : {e})")
            time.sleep(2 * 3600)

    def verifier(self):
        donnees = notes_brutes()
        toutes = [note_courte(n) for n in donnees.get("notes", [])]
        deja_vues = set(self.FICHIER.read_text().split()) if self.FICHIER.exists() else None
        self.FICHIER.write_text("\n".join(n["id"] for n in toutes))
        if deja_vues is None:
            return  # première fois : on mémorise sans rien annoncer
        nouvelles = [n for n in toutes if n["id"] not in deja_vues]
        if not nouvelles:
            return
        if self.montrer:
            self.montrer({"titre": "Nouvelle note" if len(nouvelles) == 1 else f"{len(nouvelles)} nouvelles notes",
                          "blocs": [{"tableau": [["Matière", "Devoir", "Note", "Classe"]]
                                     + [[n["matiere"], n["devoir"], n["note"], n["moyenne_classe"] or "—"]
                                        for n in nouvelles[:6]]}]})
        if len(nouvelles) == 1:
            n = nouvelles[0]
            phrase = f"Nouvelle note en {n['matiere']} : {n['note'].replace('/', ' sur ')}"
            valeur, sur = (_nombre(x) for x in (n["note"].split("/") + ["20"])[:2])
            classe = _nombre(n["moyenne_classe"])
            sur20 = valeur * 20 / sur if valeur is not None and sur else None
            if sur20 is not None and sur20 >= 16:
                phrase += " ! Excellent, bravo"
                if self.humeur:
                    self.humeur("fierte")
            elif sur20 is not None and classe is not None and sur20 >= classe + 2:
                phrase += f", bien au-dessus de la classe qui a eu {n['moyenne_classe']}, bien joué"
                if self.humeur:
                    self.humeur("joie")
            elif sur20 is not None and classe is not None and sur20 < classe - 2:
                phrase += f", la classe a eu {n['moyenne_classe']}. Pas grave, si tu veux on revoit ce chapitre ensemble"
                if self.humeur:
                    self.humeur("soutien")
            elif n["moyenne_classe"]:
                phrase += f", la classe a eu {n['moyenne_classe']} de moyenne"
            self.annoncer(phrase + ".")
        else:
            matieres = sorted({n["matiere"] for n in nouvelles})
            self.annoncer(f"Tu as {len(nouvelles)} nouvelles notes, en " + ", ".join(matieres) + ".")
