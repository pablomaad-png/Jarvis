"""Ce que Jarvis sait faire sur le Mac : rappels, agenda, contacts, applications, fichiers, écran, messages.

Ce fichier ne contient que des outils. C'est actions.py qui décide si une action est autorisée.
Rien ici ne supprime quoi que ce soit : on crée, on lit, on coche, on ouvre, on envoie (après « envoie »).
"""

import base64
import datetime
import re
import subprocess
import threading
import time
import unicodedata
import urllib.parse
from pathlib import Path

MAISON = Path.home()
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]


def simplifier(texte):
    texte = unicodedata.normalize("NFD", str(texte).lower())
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]", "", texte)


def heure_en_mots(moment):
    return f"{moment.hour} h" if moment.minute == 0 else f"{moment.hour} h {moment.minute:02d}"


def jour_en_mots(jour, aujourd_hui=None):
    aujourd_hui = aujourd_hui or datetime.date.today()
    ecart = (jour - aujourd_hui).days
    if ecart == 0:
        return "aujourd'hui"
    if ecart == 1:
        return "demain"
    if ecart == 2:
        return "après-demain"
    if 0 < ecart < 7:
        return JOURS[jour.weekday()]
    return f"{JOURS[jour.weekday()]} {jour.day} {MOIS[jour.month - 1]}"


def lire_date(texte):
    """« 2026-12-23T17:00 » ou « 2026-12-23 » → datetime (ou None)."""
    texte = str(texte or "").strip()
    if not texte:
        return None
    try:
        return datetime.datetime.fromisoformat(texte.replace("Z", ""))
    except ValueError:
        raise ValueError(f"je ne comprends pas la date « {texte} »")


def _osascript(script, *arguments, delai=20):
    """Lance un AppleScript ; les textes passent en arguments (jamais collés dans le script)."""
    resultat = subprocess.run(["osascript", "-", *map(str, arguments)], input=script,
                              capture_output=True, text=True, timeout=delai)
    if resultat.returncode != 0:
        erreur = resultat.stderr.strip()
        if "-1743" in erreur or "not allowed" in erreur.lower():
            raise PermissionError("macOS ne m'a pas encore autorisé à piloter cette application "
                                  "(Réglages Système, Confidentialité, Automatisation)")
        if "-1719" in erreur or "-25211" in erreur or "assistive" in erreur.lower():
            raise PermissionError("il me faut l'autorisation Accessibilité "
                                  "(Réglages Système, Confidentialité, Accessibilité, cocher Jarvis)")
        raise RuntimeError(erreur[-200:] or "AppleScript a échoué")
    return resultat.stdout.strip()


# --- Autorisations -------------------------------------------------------------

def _attendre(fonction):
    """Appelle une fonction Apple qui répond plus tard, et attend sa réponse."""
    fini, reponse = threading.Event(), {}

    def rappel(accorde, erreur=None):
        reponse["ok"] = bool(accorde)
        fini.set()

    fonction(rappel)
    fini.wait(180)
    return reponse.get("ok", False)


def demander_autorisations(journal=print):
    """Fait apparaître, une fois, toutes les demandes d'autorisation de macOS."""
    import Contacts
    import EventKit
    import Quartz
    etat = {}
    agenda = _magasin()
    etat["Rappels"] = _attendre(agenda.requestFullAccessToRemindersWithCompletion_)
    etat["Calendrier"] = _attendre(agenda.requestFullAccessToEventsWithCompletion_)
    etat["Contacts"] = _attendre(lambda r: Contacts.CNContactStore.alloc().init()
                                 .requestAccessForEntityType_completionHandler_(Contacts.CNEntityTypeContacts, r))
    etat["Enregistrement d'écran"] = bool(Quartz.CGPreflightScreenCaptureAccess()
                                          or Quartz.CGRequestScreenCaptureAccess())
    try:
        import ApplicationServices
        etat["Accessibilité"] = bool(ApplicationServices.AXIsProcessTrustedWithOptions(
            {ApplicationServices.kAXTrustedCheckOptionPrompt: True}))
    except Exception:
        etat["Accessibilité"] = False
    for appli in ("System Events", "Mail", "Messages"):
        try:
            _osascript(f'tell application "{appli}" to get name')
            etat[f"Pilotage de {appli}"] = True
        except Exception:
            etat[f"Pilotage de {appli}"] = False
    journal("Autorisations : " + ", ".join(f"{k} {'oui' if v else 'NON'}" for k, v in etat.items()))
    return etat


# --- Agenda et rappels (EventKit) ----------------------------------------------

_MAGASIN = None


def _magasin():
    global _MAGASIN
    if _MAGASIN is None:
        import EventKit
        _MAGASIN = EventKit.EKEventStore.alloc().init()
    return _MAGASIN


def _autorise(type_entite):
    import EventKit
    return EventKit.EKEventStore.authorizationStatusForEntityType_(type_entite) == 3  # accès complet


def _nsdate(moment):
    import Foundation
    return Foundation.NSDate.dateWithTimeIntervalSince1970_(moment.timestamp())


def _depuis_nsdate(date):
    return datetime.datetime.fromtimestamp(date.timeIntervalSince1970()) if date else None


def evenements(debut, fin):
    """Les événements du calendrier entre deux moments (anniversaires compris)."""
    import EventKit
    if not _autorise(EventKit.EKEntityTypeEvent):
        raise PermissionError("je n'ai pas encore accès à ton calendrier")
    magasin = _magasin()
    magasin.refreshSourcesIfNecessary()
    filtre = magasin.predicateForEventsWithStartDate_endDate_calendars_(_nsdate(debut), _nsdate(fin), None)
    resultat = []
    for e in magasin.eventsMatchingPredicate_(filtre) or []:
        anniversaire = e.calendar().type() == EventKit.EKCalendarTypeBirthday
        resultat.append({
            "id": str(e.eventIdentifier()),
            "titre": str(e.title() or "sans titre"),
            "debut": _depuis_nsdate(e.startDate()),
            "fin": _depuis_nsdate(e.endDate()),
            "toute_la_journee": bool(e.isAllDay()),
            "lieu": str(e.location() or ""),
            "anniversaire": anniversaire,
        })
    resultat.sort(key=lambda x: x["debut"])
    return resultat


def _nom_anniversaire(titre):
    # Le calendrier Anniversaires écrit « Anniversaire de Paul » ou « Paul’s Birthday ».
    titre = re.sub(r"(?i)^anniversaire d[e’'] ?", "", titre)
    return re.sub(r"(?i)['’]s birthday$", "", titre).strip()


def lire_agenda(debut="", fin=""):
    """Pour Claude : les événements entre deux dates (par défaut, aujourd'hui et demain)."""
    maintenant = datetime.datetime.now()
    debut = lire_date(debut) or maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
    fin = lire_date(fin) or debut + datetime.timedelta(days=2)
    if fin <= debut:
        fin = debut + datetime.timedelta(days=1)
    fin = min(fin, debut + datetime.timedelta(days=62))
    liste = []
    for e in evenements(debut, fin):
        jour = jour_en_mots(e["debut"].date())
        if e["anniversaire"]:
            liste.append({"quand": jour, "quoi": f"anniversaire de {_nom_anniversaire(e['titre'])}"})
        elif e["toute_la_journee"]:
            liste.append({"quand": f"{jour}, toute la journée", "quoi": e["titre"], "lieu": e["lieu"]})
        else:
            liste.append({"quand": f"{jour} de {heure_en_mots(e['debut'])} à {heure_en_mots(e['fin'])}",
                          "quoi": e["titre"], "lieu": e["lieu"]})
    return {"periode": f"du {jour_en_mots(debut.date())} au {jour_en_mots(fin.date())}",
            "evenements": liste or "aucun événement"}


def ajouter_evenement(titre, debut, fin="", lieu="", toute_la_journee=False):
    import EventKit
    if not _autorise(EventKit.EKEntityTypeEvent):
        raise PermissionError("je n'ai pas encore accès à ton calendrier")
    titre = re.sub(r"\s+", " ", str(titre or "")).strip()[:120]
    if not titre:
        raise ValueError("il me faut un titre")
    debut = lire_date(debut)
    if debut is None:
        raise ValueError("il me faut une date")
    fin = lire_date(fin) or debut + datetime.timedelta(hours=1)
    magasin = _magasin()
    evenement = EventKit.EKEvent.eventWithEventStore_(magasin)
    evenement.setTitle_(titre)
    evenement.setStartDate_(_nsdate(debut))
    evenement.setEndDate_(_nsdate(fin))
    evenement.setAllDay_(bool(toute_la_journee))
    if lieu:
        evenement.setLocation_(str(lieu)[:120])
    evenement.setCalendar_(magasin.defaultCalendarForNewEvents())
    ok, erreur = magasin.saveEvent_span_error_(evenement, EventKit.EKSpanThisEvent, None)
    if not ok:
        raise RuntimeError(str(erreur))
    quand = jour_en_mots(debut.date()) + ("" if toute_la_journee else f" à {heure_en_mots(debut)}")
    return f"C'est dans ton calendrier : {titre}, {quand}."


def _rappels(filtre):
    fini, boite = threading.Event(), {}

    def recu(liste):
        boite["liste"] = list(liste or [])
        fini.set()

    _magasin().fetchRemindersMatchingPredicate_completion_(filtre, recu)
    fini.wait(20)
    return boite.get("liste", [])


def _echeance(rappel):
    composants = rappel.dueDateComponents()
    if composants is None:
        return None
    import Foundation
    date = Foundation.NSCalendar.currentCalendar().dateFromComponents_(composants)
    return _depuis_nsdate(date)


def rappels_a_faire():
    import EventKit
    if not _autorise(EventKit.EKEntityTypeReminder):
        raise PermissionError("je n'ai pas encore accès à tes rappels")
    magasin = _magasin()
    filtre = magasin.predicateForIncompleteRemindersWithDueDateStarting_ending_calendars_(None, None, None)
    return [(r, _echeance(r)) for r in _rappels(filtre)]


def lire_rappels(liste=""):
    resultat = []
    for rappel, echeance in rappels_a_faire():
        nom_liste = str(rappel.calendar().title())
        if liste and simplifier(liste) not in simplifier(nom_liste):
            continue
        element = {"titre": str(rappel.title() or ""), "liste": nom_liste}
        if echeance:
            element["pour"] = jour_en_mots(echeance.date()) + (
                f" à {heure_en_mots(echeance)}" if (echeance.hour, echeance.minute) != (0, 0) else "")
            if echeance < datetime.datetime.now():
                element["en_retard"] = True
        resultat.append(element)
    resultat.sort(key=lambda e: (not e.get("en_retard"), "pour" not in e))
    return {"rappels_a_faire": resultat[:30] or "aucun", "total": len(resultat)}


def creer_rappel(titre, quand="", liste=""):
    import EventKit
    import Foundation
    if not _autorise(EventKit.EKEntityTypeReminder):
        raise PermissionError("je n'ai pas encore accès à tes rappels")
    titre = re.sub(r"\s+", " ", str(titre or "")).strip()[:150]
    if not titre:
        raise ValueError("il me faut le texte du rappel")
    magasin = _magasin()
    rappel = EventKit.EKReminder.reminderWithEventStore_(magasin)
    rappel.setTitle_(titre)
    calendrier = magasin.defaultCalendarForNewReminders()
    if liste:
        for c in magasin.calendarsForEntityType_(EventKit.EKEntityTypeReminder):
            if simplifier(liste) == simplifier(c.title()):
                calendrier = c
    rappel.setCalendar_(calendrier)
    moment = lire_date(quand)
    phrase = f"C'est noté dans tes rappels : {titre}"
    if moment:
        unites = (Foundation.NSCalendarUnitYear | Foundation.NSCalendarUnitMonth | Foundation.NSCalendarUnitDay
                  | Foundation.NSCalendarUnitHour | Foundation.NSCalendarUnitMinute)
        rappel.setDueDateComponents_(Foundation.NSCalendar.currentCalendar().components_fromDate_(unites, _nsdate(moment)))
        rappel.addAlarm_(EventKit.EKAlarm.alarmWithAbsoluteDate_(_nsdate(moment)))  # ton iPhone sonnera aussi
        phrase += f", pour {jour_en_mots(moment.date())} à {heure_en_mots(moment)}"
    ok, erreur = magasin.saveReminder_commit_error_(rappel, True, None)
    if not ok:
        raise RuntimeError(str(erreur))
    return phrase + "."


def cocher_rappel(titre):
    """Marque un rappel comme fait (il n'est pas supprimé : il reste dans les rappels terminés)."""
    cible = simplifier(titre)
    if not cible:
        raise ValueError("lequel ?")
    candidats = [r for r, _ in rappels_a_faire() if cible in simplifier(r.title() or "")]
    if not candidats:
        raise ValueError(f"je ne trouve pas de rappel « {titre} »")
    if len(candidats) > 1:
        exact = [r for r in candidats if simplifier(r.title()) == cible]
        if len(exact) != 1:
            raise ValueError("plusieurs rappels correspondent : " + ", ".join(str(r.title()) for r in candidats[:4]))
        candidats = exact
    rappel = candidats[0]
    rappel.setCompleted_(True)
    ok, erreur = _magasin().saveReminder_commit_error_(rappel, True, None)
    if not ok:
        raise RuntimeError(str(erreur))
    return f"C'est coché : {rappel.title()}."


def batterie():
    """{"pourcentage": 94, "en_charge": False}, ou None (Mac sans batterie)."""
    try:
        sortie = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return None
    m = re.search(r"(\d+)%;\s*([a-z ]+)", sortie)
    if not m:
        return None
    return {"pourcentage": int(m.group(1)), "en_charge": m.group(2).strip() in ("charging", "charged", "finishing charge")
            or "AC Power" in sortie}


def details_du_jour():
    """Pour l'écran du récap : rendez-vous du jour, anniversaires de la semaine, rappels du jour ou en retard."""
    import EventKit
    maintenant = datetime.datetime.now()
    resultat = {"evenements": [], "anniversaires": [], "rappels": []}
    if _autorise(EventKit.EKEntityTypeEvent):
        minuit = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
        for e in evenements(minuit, minuit + datetime.timedelta(days=8)):
            if e["anniversaire"]:
                ecart = (e["debut"].date() - maintenant.date()).days
                nom = _nom_anniversaire(e["titre"])
                if nom not in [a["nom"] for a in resultat["anniversaires"]]:
                    resultat["anniversaires"].append({"nom": nom, "dans": ecart})
            elif e["debut"].date() == maintenant.date() and (e["toute_la_journee"] or e["fin"] > maintenant):
                resultat["evenements"].append({"titre": e["titre"],
                                               "heure": "" if e["toute_la_journee"] else heure_en_mots(e["debut"])})
    if _autorise(EventKit.EKEntityTypeReminder):
        for r, ech in rappels_a_faire():
            if ech and ech.date() <= maintenant.date():
                resultat["rappels"].append({"titre": str(r.title() or ""), "en_retard": ech.date() < maintenant.date()})
    return resultat


def resume_du_jour():
    """Pour le récap : rendez-vous du jour, anniversaires proches, rappels du jour."""
    import EventKit
    maintenant = datetime.datetime.now()
    phrases = []
    if _autorise(EventKit.EKEntityTypeEvent):
        minuit = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
        tous = evenements(minuit, minuit + datetime.timedelta(days=8))
        aujourdhui = [e for e in tous if not e["anniversaire"] and e["debut"].date() == maintenant.date()
                      and (e["toute_la_journee"] or e["fin"] > maintenant)]
        if aujourdhui:
            morceaux = [e["titre"] if e["toute_la_journee"] else f"{e['titre']} à {heure_en_mots(e['debut'])}"
                        for e in aujourdhui[:3]]
            phrases.append("Aujourd'hui : " + ", puis ".join(morceaux) + ".")
        vus = set()
        for e in tous:
            if e["anniversaire"] and e["titre"] not in vus:
                vus.add(e["titre"])
                ecart = (e["debut"].date() - maintenant.date()).days
                nom = _nom_anniversaire(e["titre"])
                if ecart == 0:
                    phrases.append(f"C'est l'anniversaire de {nom} aujourd'hui !")
                elif ecart == 1:
                    phrases.append(f"Demain, c'est l'anniversaire de {nom}.")
                else:
                    phrases.append(f"Dans {ecart} jours, c'est l'anniversaire de {nom}.")
            if len(vus) >= 2:
                break
    if _autorise(EventKit.EKEntityTypeReminder):
        du_jour = [r for r, ech in rappels_a_faire() if ech and ech.date() <= maintenant.date()]
        if len(du_jour) == 1:
            phrases.append(f"Un rappel pour aujourd'hui : {du_jour[0].title()}.")
        elif du_jour:
            phrases.append(f"Tu as {len(du_jour)} rappels pour aujourd'hui.")
    return " ".join(phrases)


class VeilleurAgenda:
    """Prévient à voix haute une heure, puis dix minutes avant chaque rendez-vous."""

    def __init__(self, annoncer):
        self.annoncer = annoncer
        self.deja_dit = set()

    def demarrer(self):
        threading.Thread(target=self._tourner, daemon=True).start()

    def _tourner(self):
        import EventKit
        while True:
            try:
                if _autorise(EventKit.EKEntityTypeEvent):
                    self._verifier()
            except Exception as e:
                print(f"(agenda : {e})")
            time.sleep(60)

    def _verifier(self):
        maintenant = datetime.datetime.now()
        for e in evenements(maintenant, maintenant + datetime.timedelta(minutes=62)):
            if e["toute_la_journee"] or e["anniversaire"] or e["debut"] < maintenant:
                continue
            minutes = (e["debut"] - maintenant).total_seconds() / 60
            for seuil, texte in ((10, "Dans dix minutes"), (60, "Dans une heure")):
                cle = (e["id"], e["debut"], seuil)
                if minutes <= seuil and cle not in self.deja_dit:
                    self.deja_dit.add(cle)
                    if seuil == 60 and minutes <= 15:
                        continue  # trop tard pour « une heure » : on dira « dix minutes »
                    lieu = f", {e['lieu'].splitlines()[0]}" if e["lieu"] else ""
                    self.annoncer(f"{texte} : {e['titre']}{lieu}.")
                    break


# --- Contacts ------------------------------------------------------------------

def chercher_contact(nom):
    """Renvoie la liste des contacts dont le nom ressemble : nom, mails, numéros."""
    import Contacts
    if Contacts.CNContactStore.authorizationStatusForEntityType_(Contacts.CNEntityTypeContacts) != 3:
        raise PermissionError("je n'ai pas encore accès à tes contacts")
    magasin = Contacts.CNContactStore.alloc().init()
    cles = [Contacts.CNContactGivenNameKey, Contacts.CNContactFamilyNameKey, Contacts.CNContactNicknameKey,
            Contacts.CNContactEmailAddressesKey, Contacts.CNContactPhoneNumbersKey]
    filtre = Contacts.CNContact.predicateForContactsMatchingName_(str(nom).strip())
    trouves, _ = magasin.unifiedContactsMatchingPredicate_keysToFetch_error_(filtre, cles, None)
    resultat = []
    for c in trouves or []:
        resultat.append({
            "nom": f"{c.givenName()} {c.familyName()}".strip() or str(c.nickname()),
            "mails": [str(m.value()) for m in c.emailAddresses()],
            "numeros": [str(n.value().stringValue()) for n in c.phoneNumbers()],
        })
    return resultat


def _numero_international(numero):
    chiffres = re.sub(r"[^\d+]", "", numero)
    if chiffres.startswith("00"):
        chiffres = "+" + chiffres[2:]
    if chiffres.startswith("0") and len(chiffres) == 10:
        chiffres = "+33" + chiffres[1:]  # numéro français
    return chiffres


# --- Applications --------------------------------------------------------------

DOSSIERS_APPS = [Path("/Applications"), Path("/Applications/Utilities"), Path("/System/Applications"),
                 Path("/System/Applications/Utilities"), MAISON / "Applications",
                 Path("/System/Library/CoreServices/Applications")]


def applications_installees():
    """{nom simplifié : chemin} pour toutes les apps, avec leur nom français s'il existe."""
    import Foundation
    gestionnaire = Foundation.NSFileManager.defaultManager()
    apps = {}
    for dossier in DOSSIERS_APPS:
        if not dossier.is_dir():
            continue
        for chemin in dossier.glob("*.app"):
            apps.setdefault(simplifier(chemin.stem), str(chemin))
            nom_affiche = str(gestionnaire.displayNameAtPath_(str(chemin))).removesuffix(".app")
            apps.setdefault(simplifier(nom_affiche), str(chemin))
    return apps


# Noms français des applications d'Apple (Python ne voit que leur nom anglais).
NOMS_FRANCAIS = {
    "reglagessysteme": "System Settings", "reglages": "System Settings", "preferencessysteme": "System Settings",
    "calendrier": "Calendar", "agenda": "Calendar", "rappels": "Reminders", "plans": "Maps", "carte": "Maps",
    "horloge": "Clock", "musique": "Music", "apercu": "Preview", "calculette": "Calculator",
    "calculatrice": "Calculator", "dictionnaire": "Dictionary", "livres": "Books", "meteo": "Weather",
    "bourse": "Stocks", "dictaphone": "VoiceMemos", "memosvocaux": "VoiceMemos", "localiser": "FindMy",
    "raccourcis": "Shortcuts", "telephone": "Phone", "jeux": "Games", "motsdepasse": "Passwords",
    "moniteurdactivite": "Activity Monitor", "capturedecran": "Screenshot", "editeurdescript": "Script Editor",
    "lancement": "Launchpad", "lanceur": "Launchpad", "maison": "Home", "telechargements": "Finder",
}


def trouver_application(nom, surnoms=None):
    cible = simplifier(nom)
    if not cible:
        raise ValueError("quelle application ?")
    apps = applications_installees()
    if cible in NOMS_FRANCAIS and simplifier(NOMS_FRANCAIS[cible]) in apps:
        return apps[simplifier(NOMS_FRANCAIS[cible])]
    if surnoms and cible in surnoms:  # surnoms de actions.ini (« musique » = Music…)
        vrai = simplifier(surnoms[cible])
        if vrai in apps:
            return apps[vrai]
    if cible in apps:
        return apps[cible]
    proches = sorted((n for n in apps if n.startswith(cible) or cible in n), key=len)
    if proches:
        return apps[proches[0]]
    raise ValueError(f"je ne trouve pas d'application « {nom} » sur ton Mac")


def nom_application(chemin):
    import Foundation
    return str(Foundation.NSFileManager.defaultManager().displayNameAtPath_(chemin)).removesuffix(".app")


def _nom_dit(nom, chemin, surnoms):
    """Le nom à dire : celui que tu as employé s'il est français (« calculette »), sinon le vrai nom."""
    if simplifier(nom) in NOMS_FRANCAIS or (surnoms and simplifier(nom) in surnoms):
        return str(nom).strip().capitalize()
    return nom_application(chemin)


def ouvrir_application(nom, surnoms=None):
    chemin = trouver_application(nom, surnoms)
    subprocess.run(["open", "-a", chemin], check=True, timeout=20)
    return f"J'ouvre {_nom_dit(nom, chemin, surnoms)}."


def quitter_application(nom, surnoms=None):
    chemin = trouver_application(nom, surnoms)
    vrai_nom = Path(chemin).stem
    if vrai_nom in ("Finder", "Jarvis"):
        raise PermissionError(f"je ne quitte pas {vrai_nom}")
    # « quit » normal : l'application demande d'enregistrer s'il le faut, rien n'est perdu.
    _osascript('on run argv\n if application (item 1 of argv) is running then '
               'tell application (item 1 of argv) to quit\nend run', vrai_nom)
    return f"J'ai fermé {_nom_dit(nom, chemin, surnoms)}."


# --- Fichiers ------------------------------------------------------------------

EXCLUS = ("/Library/", "/.Trash/", "/node_modules/", "/.git/", "/mes-projets/Jarvis/")


def chercher_fichiers(recherche, maximum=8):
    mots = [m for m in re.findall(r"\w+", str(recherche).lower()) if len(m) > 1][:6]
    if not mots:
        raise ValueError("que dois-je chercher ?")
    # Dans le nom du fichier d'abord, puis dans son contenu.
    requete_nom = " && ".join(f'kMDItemDisplayName == "*{m}*"cd' for m in mots)
    trouves = []
    for requete in (requete_nom, " ".join(mots)):
        sortie = subprocess.run(["mdfind", "-onlyin", str(MAISON), requete], stderr=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, text=True, timeout=15).stdout.splitlines()
        for chemin in sortie:
            if chemin not in trouves and not any(x in chemin + "/" for x in EXCLUS) and Path(chemin).is_file():
                trouves.append(chemin)
        if len(trouves) >= maximum:
            break
    trouves.sort(key=lambda c: Path(c).stat().st_mtime, reverse=True)
    resultat = []
    for chemin in trouves[:maximum]:
        modifie = datetime.datetime.fromtimestamp(Path(chemin).stat().st_mtime)
        resultat.append({"chemin": chemin.replace(str(MAISON), "~", 1),
                         "modifie": jour_en_mots(modifie.date())})
    return {"fichiers": resultat or "aucun fichier trouvé"}


def _chemin_sur(chemin):
    vrai = Path(str(chemin).strip()).expanduser().resolve()
    if MAISON not in vrai.parents or not vrai.exists():
        raise ValueError("ce fichier n'existe pas dans ton dossier personnel")
    return vrai


def ouvrir_fichier(chemin):
    vrai = _chemin_sur(chemin)
    subprocess.run(["open", str(vrai)], check=True, timeout=20)
    return f"J'ouvre {vrai.name}."


def lire_fichier(chemin, maximum=12000):
    vrai = _chemin_sur(chemin)
    if vrai.is_dir():
        return {"dossier": vrai.name, "contenu": sorted(p.name for p in vrai.iterdir())[:60]}
    if vrai.suffix.lower() == ".pdf":
        import Foundation
        import Quartz
        document = Quartz.PDFDocument.alloc().initWithURL_(Foundation.NSURL.fileURLWithPath_(str(vrai)))
        texte = str(document.string() or "") if document else ""
        if not texte.strip():
            texte = "(ce PDF ne contient que des images : ouvre-le à l'écran et demande-moi de regarder)"
    elif vrai.suffix.lower() in (".docx", ".doc", ".rtf", ".pages", ".odt", ".html"):
        texte = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(vrai)],
                               capture_output=True, text=True, timeout=30).stdout
    else:
        texte = vrai.read_text(encoding="utf-8", errors="replace")
    return {"fichier": vrai.name, "texte": texte[:maximum], "tronque": len(texte) > maximum}


# --- Écran ---------------------------------------------------------------------

DERNIERE_CAPTURE = {}


def taille_pour_claude(largeur, hauteur, bord=1568, jetons=1568):
    """La plus grande taille que Claude lit sans la réduire lui-même (sinon ses coordonnées de clic
    ne correspondent plus à notre photo et il clique à côté). Méthode de la doc d'Anthropic."""
    import math
    tient = lambda l, h: (math.ceil(l / 28) * 28 <= bord and math.ceil(h / 28) * 28 <= bord
                          and math.ceil(l / 28) * math.ceil(h / 28) <= jetons)
    if tient(largeur, hauteur):
        return largeur, hauteur
    rapport, bas, haut = largeur / hauteur, 1, largeur
    while bas + 1 < haut:
        milieu = (bas + haut) // 2
        if tient(milieu, max(round(milieu / rapport), 1)):
            bas = milieu
        else:
            haut = milieu
    return bas, max(round(bas / rapport), 1)


def _image_ecran():
    import Quartz
    if not Quartz.CGPreflightScreenCaptureAccess():
        Quartz.CGRequestScreenCaptureAccess()
        raise PermissionError("il me faut l'autorisation Enregistrement de l'écran "
                              "(Réglages Système, Confidentialité, cocher Jarvis, puis relancer Jarvis)")
    # Résolution « normale » (pas Retina) : quatre fois moins de pixels à traiter, bien plus rapide.
    image = Quartz.CGWindowListCreateImage(Quartz.CGRectInfinite, Quartz.kCGWindowListOptionOnScreenOnly,
                                           Quartz.kCGNullWindowID, Quartz.kCGWindowImageNominalResolution)
    if image is None:
        raise RuntimeError("la capture d'écran a échoué")
    return image


def _reduire(image, largeur, hauteur):
    import Quartz
    contexte = Quartz.CGBitmapContextCreate(None, largeur, hauteur, 8, largeur * 4,
                                            Quartz.CGColorSpaceCreateDeviceRGB(), Quartz.kCGImageAlphaNoneSkipLast)
    Quartz.CGContextSetInterpolationQuality(contexte, Quartz.kCGInterpolationHigh)
    Quartz.CGContextDrawImage(contexte, Quartz.CGRectMake(0, 0, largeur, hauteur), image)
    return contexte


def capture_ecran_jpeg():
    """Photo de l'écran, gardée en mémoire seulement (jamais écrite sur le disque). Environ 0,03 s."""
    import Foundation
    import Quartz
    image = _image_ecran()
    largeur, hauteur = taille_pour_claude(Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image))
    petite = Quartz.CGBitmapContextCreateImage(_reduire(image, largeur, hauteur))
    # Pour les clics : la taille de l'image envoyée à Claude, et celle de l'écran en points.
    bornes = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    DERNIERE_CAPTURE.update(largeur=largeur, hauteur=hauteur, ecran_l=bornes.size.width, ecran_h=bornes.size.height)
    jpeg = Foundation.NSMutableData.data()
    dest = Quartz.CGImageDestinationCreateWithData(jpeg, "public.jpeg", 1, None)
    Quartz.CGImageDestinationAddImage(dest, petite, {Quartz.kCGImageDestinationLossyCompressionQuality: 0.75})
    Quartz.CGImageDestinationFinalize(dest)
    return base64.b64encode(bytes(jpeg)).decode("ascii")


def _empreinte():
    """Une minuscule image de l'écran (96 × 60), pour savoir s'il bouge encore."""
    import Quartz
    contexte = _reduire(_image_ecran(), 96, 60)
    return bytes(Quartz.CGBitmapContextGetData(contexte).as_buffer(96 * 60 * 4))


def _ecart(a, b):
    """Part des points de l'image qui ont changé (de 0 à 1)."""
    import numpy as np
    a = np.frombuffer(a, dtype=np.uint8).astype(np.int16)
    b = np.frombuffer(b, dtype=np.uint8).astype(np.int16)
    return float(np.mean(np.abs(a - b) > 24))


def attendre_ecran(avant, debut_max=1.0, total_max=3.0):
    """Après un geste : attend que l'écran ait réagi puis se soit posé, au lieu d'une pause fixe.

    avant : l'empreinte prise juste avant le geste. Si rien ne bouge pendant debut_max secondes,
    on n'attend pas plus. Une vidéo qui tourne ne bloque pas : on s'arrête à total_max.
    """
    depart = time.time()
    try:
        precedente, a_bouge = avant, False
        while time.time() - depart < total_max:
            time.sleep(0.12)
            actuelle = _empreinte()
            if not a_bouge:
                if _ecart(actuelle, avant) > 0.002:
                    a_bouge = True
                elif time.time() - depart > debut_max:
                    return
            elif _ecart(actuelle, precedente) < 0.002:
                return  # deux images identiques d'affilée : la page est chargée
            precedente = actuelle
    except Exception:
        time.sleep(max(0.0, 0.6 - (time.time() - depart)))


def capture_ecran_fichier():
    """Capture d'écran demandée par l'utilisateur : enregistrée sur le Bureau, comme Cmd+Maj+3."""
    moment = datetime.datetime.now()
    chemin = MAISON / "Desktop" / f"Capture Jarvis {moment:%Y-%m-%d à %H.%M.%S}.png"
    subprocess.run(["screencapture", "-x", str(chemin)], check=True, timeout=20)
    return "Capture d'écran enregistrée sur ton Bureau."


# --- Réglages du Mac -----------------------------------------------------------

def luminosite(sens, fois=4):
    code = 144 if sens == "plus" else 145
    fois = max(1, min(16, int(fois)))
    _osascript(f'tell application "System Events" to repeat {fois} times\nkey code {code}\nend repeat')
    return "Luminosité augmentée." if sens == "plus" else "Luminosité baissée."


def mode_sombre(etat):
    valeur = {"oui": "true", "non": "false"}.get(etat, "not dark mode")
    _osascript('tell application "System Events" to tell appearance preferences to '
               f'set dark mode to {valeur}')
    return "C'est fait."


# --- Internet ------------------------------------------------------------------

def recherche_google(requete):
    requete = str(requete or "").strip()[:200]
    if not requete:
        raise ValueError("que dois-je chercher ?")
    subprocess.run(["open", "https://www.google.com/search?q=" + urllib.parse.quote(requete)],
                   check=True, timeout=20)
    return f"Voici la recherche Google pour {requete}."


def ouvrir_site(adresse):
    """Ouvre directement une page web dans le navigateur (bien plus rapide que de cliquer pour y aller)."""
    adresse = str(adresse or "").strip()[:500]
    if not re.match(r"^https?://", adresse, re.I):
        adresse = "https://" + adresse.lstrip("/")
    if not re.match(r"^https?://[a-z0-9.-]+\.[a-z]{2,}(/|$|\?|:|#)", adresse, re.I):
        raise ValueError("ce n'est pas une adresse de site")
    subprocess.run(["open", adresse], check=True, timeout=20)
    return f"J'ouvre {urllib.parse.urlparse(adresse).netloc.removeprefix('www.')}."


# --- Messages ------------------------------------------------------------------

def envoyer_mail(adresse, sujet, texte):
    script = '''on run argv
tell application "Mail"
  set m to make new outgoing message with properties {subject:(item 2 of argv), content:(item 3 of argv), visible:false}
  tell m to make new to recipient at end of to recipients with properties {address:(item 1 of argv)}
  send m
end tell
end run'''
    _osascript(script, adresse, sujet, texte, delai=60)


def envoyer_imessage(numero, texte):
    script = '''on run argv
tell application "Messages"
  set compte to 1st account whose service type = iMessage
  send (item 2 of argv) to participant (item 1 of argv) of compte
end tell
end run'''
    _osascript(script, numero, texte, delai=60)


def envoyer_whatsapp(numero, texte):
    """Ouvre la discussion WhatsApp avec le message déjà écrit, puis appuie sur Entrée."""
    numero = _numero_international(numero).lstrip("+")
    subprocess.run(["open", f"whatsapp://send?phone={numero}&text={urllib.parse.quote(texte)}"],
                   check=True, timeout=20)
    for _ in range(20):  # on attend que WhatsApp soit au premier plan, au plus 10 secondes
        time.sleep(0.5)
        devant = _osascript('tell application "System Events" to get name of first process whose frontmost is true')
        if devant.lower().startswith("whatsapp"):
            break
    else:
        raise RuntimeError("WhatsApp ne s'est pas ouvert : le message n'est pas parti")
    time.sleep(1.5)  # le temps que la discussion s'affiche
    _osascript('tell application "System Events" to tell (first process whose frontmost is true) '
               'to if name starts with "WhatsApp" then key code 36')



# --- Pilotage de l'écran (souris, clavier) ------------------------------------------------------
# Il faut l'autorisation Accessibilité. Garde-fous dans le code, pas seulement dans les consignes :
# pas de clic sur un bouton qui envoie, supprime, paie ou publie ; pas de raccourci qui efface ;
# pas de touche Entrée dans une messagerie (ça enverrait un message sans « envoie »).

BOUTONS_INTERDITS = re.compile(
    r"envo[iy]|send|supprim|delete|effac|corbeille|trash|payer|paiement|pay\b|acheter|achat|buy|commander|"
    r"checkout|publier|publish|post\b|poster|vider|désinstall|desinstall|uninstall|réinitialis|reset|"
    r"déconnex|logout|log out|sign out|mot de passe|password|retirer|virement", re.I)
MESSAGERIES = ("Messages", "WhatsApp", "Mail", "Discord", "Telegram", "Signal", "Messenger", "Slack", "Microsoft Teams")


def accessibilite_ok():
    import ApplicationServices
    return bool(ApplicationServices.AXIsProcessTrusted())


def _verifier_acces():
    if not accessibilite_ok():
        raise PermissionError("il me faut l'autorisation Accessibilité (Réglages Système, Confidentialité "
                              "et sécurité, Accessibilité, activer Jarvis)")


def _vers_ecran(x, y):
    """Coordonnées sur la photo envoyée à Claude → points de l'écran."""
    c = DERNIERE_CAPTURE
    if not c:
        raise RuntimeError("je dois d'abord regarder l'écran")
    return float(x) * c["ecran_l"] / c["largeur"], float(y) * c["ecran_h"] / c["hauteur"]


def _textes_element(x, y):
    """Ce qui est écrit sur l'élément sous la souris (et ses parents), lu par l'Accessibilité."""
    import ApplicationServices as AS
    textes = []
    erreur, element = AS.AXUIElementCopyElementAtPosition(AS.AXUIElementCreateSystemWide(), x, y, None)
    for _ in range(3):
        if erreur or element is None:
            break
        for attribut in ("AXTitle", "AXDescription", "AXValue", "AXHelp", "AXRoleDescription"):
            e, valeur = AS.AXUIElementCopyAttributeValue(element, attribut, None)
            if not e and isinstance(valeur, str) and valeur.strip():
                textes.append(valeur.strip()[:80])
        erreur, element = AS.AXUIElementCopyAttributeValue(element, "AXParent", None)
    return textes


# Si tu bouges toi-même la souris pendant que Jarvis pilote, il comprend que tu reprends la main.
SOURIS = {"pos": None}


def position_souris():
    import Quartz
    point = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return point.x, point.y


def noter_souris():
    SOURIS["pos"] = position_souris()


def souris_bougee_par_toi():
    if SOURIS["pos"] is None:
        return False
    x, y = position_souris()
    return abs(x - SOURIS["pos"][0]) + abs(y - SOURIS["pos"][1]) > 60


def application_devant():
    return _osascript('tell application "System Events" to get name of first process whose frontmost is true')


def cliquer(x, y, double=False):
    import Quartz
    _verifier_acces()
    px, py = _vers_ecran(x, y)
    textes = _textes_element(px, py)
    interdit = next((t for t in textes[:4] if BOUTONS_INTERDITS.search(t)), None)
    if interdit:
        raise PermissionError(f"je ne clique pas sur « {interdit} » : ça pourrait envoyer, supprimer ou payer "
                              "quelque chose. Fais-le toi-même si tu le veux")
    position = Quartz.CGPointMake(px, py)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(
        None, Quartz.kCGEventMouseMoved, position, Quartz.kCGMouseButtonLeft))
    time.sleep(0.05)
    for n in ((1, 2) if double else (1,)):
        for genre in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            evenement = Quartz.CGEventCreateMouseEvent(None, genre, position, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(evenement, Quartz.kCGMouseEventClickState, n)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, evenement)
            time.sleep(0.03)
    SOURIS["pos"] = (px, py)
    return f"clic sur {textes[0] if textes else 'la position demandée'}"


def taper(texte):
    import Quartz
    _verifier_acces()
    texte = str(texte or "")[:2000].replace("\n", " ")  # pas de retour à la ligne : ça pourrait envoyer
    for i in range(0, len(texte), 20):  # 20 caractères au plus par événement, sinon le Mac en perd
        morceau = texte[i:i + 20]
        for appui in (True, False):
            evenement = Quartz.CGEventCreateKeyboardEvent(None, 0, appui)
            Quartz.CGEventKeyboardSetUnicodeString(evenement, len(morceau), morceau)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, evenement)
        time.sleep(0.02)
    return "texte tapé"


TOUCHES = {"entree": 36, "entrée": 36, "return": 36, "enter": 36, "tab": 48, "espace": 49, "space": 49,
           "effacer": 51, "delete": 51, "backspace": 51, "echap": 53, "échap": 53, "escape": 53, "esc": 53,
           "gauche": 123, "left": 123, "droite": 124, "right": 124, "bas": 125, "down": 125, "haut": 126, "up": 126,
           "pageup": 116, "pagedown": 121, "debut": 115, "home": 115, "fin": 119, "end": 119}
LETTRES = {"a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
           "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
           "7": 26, "-": 27, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40,
           "n": 45, "m": 46, ",": 43, ".": 47, "/": 44}


def raccourci(touches):
    """« cmd+t », « entree », « cmd+shift+4 »… (les noms des touches sont ceux d'un clavier QWERTY Apple)."""
    import Quartz
    _verifier_acces()
    morceaux = [m.strip().lower() for m in str(touches or "").replace(" ", "+").split("+") if m.strip()]
    drapeaux, touche = 0, None
    modificateurs = {"cmd": Quartz.kCGEventFlagMaskCommand, "commande": Quartz.kCGEventFlagMaskCommand,
                     "command": Quartz.kCGEventFlagMaskCommand, "shift": Quartz.kCGEventFlagMaskShift,
                     "maj": Quartz.kCGEventFlagMaskShift, "alt": Quartz.kCGEventFlagMaskAlternate,
                     "option": Quartz.kCGEventFlagMaskAlternate, "ctrl": Quartz.kCGEventFlagMaskControl,
                     "control": Quartz.kCGEventFlagMaskControl}
    for m in morceaux:
        if m in modificateurs:
            drapeaux |= modificateurs[m]
        elif m in TOUCHES:
            touche = TOUCHES[m]
        elif m in LETTRES:
            touche = LETTRES[m]
        else:
            raise ValueError(f"je ne connais pas la touche « {m} »")
    if touche is None:
        raise ValueError("quelle touche ?")
    if touche == 51 and drapeaux & (Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskAlternate):
        raise PermissionError("ce raccourci efface ou met à la corbeille : je ne le fais pas")
    if touche == 36 and (drapeaux & Quartz.kCGEventFlagMaskCommand or application_devant() in MESSAGERIES):
        raise PermissionError("Entrée enverrait le message : seul toi peux l'envoyer, ou dis « envoie » "
                              "et je passe par un brouillon")
    for appui in (True, False):
        evenement = Quartz.CGEventCreateKeyboardEvent(None, touche, appui)
        Quartz.CGEventSetFlags(evenement, drapeaux)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, evenement)
        time.sleep(0.03)
    return f"raccourci {touches}"


def fermer_page():
    """Ferme l'onglet ou la fenêtre de devant, comme Cmd+W : une app demande toujours avant de perdre un travail.
    Par System Events, pour que ce soit la bonne touche même sur un clavier AZERTY."""
    _verifier_acces()
    devant = application_devant()
    if devant.lower() in ("terminal", "iterm2", "iterm"):
        raise PermissionError(f"je ne ferme pas {devant} : ça pourrait arrêter un programme en cours")
    _osascript('tell application "System Events" to keystroke "w" using command down')
    return f"page fermée dans {devant}"


def defiler(sens="bas", quantite=5, x=None, y=None):
    import Quartz
    _verifier_acces()
    if x is not None and y is not None:
        px, py = _vers_ecran(x, y)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(
            None, Quartz.kCGEventMouseMoved, Quartz.CGPointMake(px, py), Quartz.kCGMouseButtonLeft))
        SOURIS["pos"] = (px, py)
    pas = max(1, min(30, int(quantite))) * (-1 if sens in ("bas", "down") else 1)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap,
                       Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, pas * 3))
    return f"défilement vers le {sens}"


# --- Musique (touches multimédia : marche avec Musique, Deezer, Spotify, YouTube…) -------------------

def touche_media(commande):
    import AppKit
    import Quartz
    _verifier_acces()
    code = {"lecture": 16, "pause": 16, "play": 16, "suivant": 17, "next": 17, "precedent": 18, "précédent": 18}.get(
        str(commande).lower())
    if code is None:
        raise ValueError("lecture, pause, suivant ou précédent ?")
    for appui in (True, False):
        donnees = (code << 16) | ((0xA if appui else 0xB) << 8)
        evenement = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeSystemDefined, (0, 0), 0xA00 if appui else 0xB00, 0, 0, None, 8, donnees, -1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, evenement.CGEvent())
    return {"lecture": "C'est parti pour la musique.", "pause": "Musique en pause."}.get(str(commande).lower(), "C'est fait.")
