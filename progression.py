"""Comment Jarvis apprend et progresse tout seul (sans jamais toucher à son code ni à ses règles).

- lecons.md       : ce qu'il a appris de tes réactions (« trop long », « j'adore quand… »). On ajoute, on n'efface jamais.
- routines.json   : les enchaînements d'actions qu'il a créés avec ton accord (seulement des actions déjà autorisées).
- progression.json: son niveau, son expérience, ses statistiques de la semaine, tes habitudes (heure + thème,
                    jamais le texte de ce que tu dis).
- profil.md       : la fiche qu'il se fait de toi chaque dimanche à partir de memoire.md (ajoutée à la suite).
- idees.md        : les capacités qui lui manquent, à coder ensemble plus tard.
"""

import collections
import datetime
import json
import re
import threading
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
LECONS = DOSSIER / "lecons.md"
ROUTINES = DOSSIER / "routines.json"
ETAT = DOSSIER / "progression.json"
PROFIL = DOSSIER / "profil.md"
IDEES = DOSSIER / "idees.md"

VERROU = threading.Lock()

# --- Niveaux -------------------------------------------------------------------------------------

TITRES = ["Assistant débutant", "Assistant curieux", "Assistant attentif", "Assistant confirmé", "Bras droit",
          "Coéquipier", "Ton expert", "Partenaire de choc", "Cerveau de l'équipe", "Légende"]

GAINS = {  # ce que rapporte chaque progrès, en points d'expérience
    "fait": 10,          # il apprend quelque chose sur toi
    "suivi": 5,          # il note un événement pour t'en demander des nouvelles
    "lecon": 15,         # il tire une leçon de ta réaction
    "routine": 30,       # il crée une routine
    "routine_lancee": 5,
    "quiz": 20,          # un quiz réussi ensemble (70 % ou plus)
    "fiche": 3,          # une fiche de révision réussie
    "conversation": 2,
    "bilan": 25,         # son bilan de la semaine
    "idee": 5,
}


def seuil(niveau):
    """Expérience nécessaire pour atteindre ce niveau : 0, 100, 300, 600, 1000, 1500…"""
    return 50 * niveau * (niveau - 1)


def niveau_de(xp):
    n = 1
    while xp >= seuil(n + 1):
        n += 1
    return n


def titre(niveau):
    return TITRES[min(niveau, len(TITRES)) - 1]


def _vide():
    return {"xp": 0, "compteurs": {}, "semaine": {}, "habitudes": [], "propositions": {},
            "ne_plus_proposer": [], "dernier_bilan": "", "debut": datetime.date.today().isoformat()}


def lire_etat():
    try:
        etat = json.loads(ETAT.read_text(encoding="utf-8"))
        return {**_vide(), **etat}
    except (OSError, ValueError):
        etat = _vide()
        # Première fois : il part avec l'expérience de ce qu'il sait déjà de toi.
        try:
            import actions
            faits = [l for l in actions.lire_memoire().splitlines() if l.startswith("- ") and "[suivi" not in l]
            etat["xp"] = len(faits) * GAINS["fait"]
            etat["compteurs"]["fait"] = len(faits)
        except Exception:
            pass
        _ecrire(etat)
        return etat


def _ecrire(etat):
    provisoire = ETAT.with_suffix(".tmp")
    provisoire.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
    provisoire.replace(ETAT)


def gagner(raison, fois=1):
    """Ajoute de l'expérience. Renvoie le nouveau niveau s'il vient d'en passer un, sinon None."""
    points = GAINS.get(raison, 0) * fois
    with VERROU:
        etat = lire_etat()
        avant = niveau_de(etat["xp"])
        etat["xp"] += points
        etat["compteurs"][raison] = etat["compteurs"].get(raison, 0) + fois
        etat["semaine"][raison] = etat["semaine"].get(raison, 0) + fois
        _ecrire(etat)
        apres = niveau_de(etat["xp"])
    return apres if apres > avant else None


def compter(stat, fois=1):
    """Statistiques de la semaine qui ne rapportent rien (coupures, répétitions, échecs…)."""
    with VERROU:
        etat = lire_etat()
        etat["semaine"][stat] = etat["semaine"].get(stat, 0) + fois
        _ecrire(etat)


def resume_niveau():
    etat = lire_etat()
    n, xp = niveau_de(etat["xp"]), etat["xp"]
    c = etat["compteurs"]
    return {"niveau": n, "titre": titre(n), "xp": xp, "debut_niveau": seuil(n), "niveau_suivant": seuil(n + 1),
            "titre_suivant": titre(n + 1), "faits": c.get("fait", 0), "lecons": len(lire_lecons()),
            "routines": len(lire_routines()), "quiz": c.get("quiz", 0), "conversations": c.get("conversation", 0)}


def carte_niveau(fete=False):
    r = resume_niveau()
    return {"position": "droite", "couleur": "or", "icone": "⚡", "etiquette": "Progression de Jarvis",
            "titre": f"Niveau {r['niveau']} · {r['titre']}", "fete": fete, "epingle": fete,
            "blocs": [{"niveau": r}]}


# --- Leçons --------------------------------------------------------------------------------------

def lire_lecons():
    if not LECONS.exists():
        return []
    return [l[2:] for l in LECONS.read_text(encoding="utf-8").splitlines() if l.startswith("- ")]


def ajouter_lecon(lecon):
    lecon = re.sub(r"\s+", " ", str(lecon or "")).strip()[:250]
    if not lecon:
        return None
    if not LECONS.exists():
        LECONS.write_text("# Ce que Jarvis a appris de tes réactions\n\n"
                          "Il relit ces leçons à chaque conversation. Tu peux en modifier ou en retirer avec TextEdit.\n\n",
                          encoding="utf-8")
    deja = {_simple(l.rsplit(" (", 1)[0]) for l in lire_lecons()}
    if _simple(lecon) in deja:
        return None
    with open(LECONS, "a", encoding="utf-8") as f:
        f.write(f"- {lecon} ({datetime.date.today():%d/%m/%Y})\n")
    return gagner("lecon")


def _simple(texte):
    import unicodedata
    texte = unicodedata.normalize("NFD", str(texte).lower())
    return re.sub(r"[^a-z0-9 ]", "", "".join(c for c in texte if unicodedata.category(c) != "Mn")).strip()


def ne_plus_proposer(theme):
    theme = str(theme or "").strip().lower()
    if not theme:
        return
    with VERROU:
        etat = lire_etat()
        if theme not in etat["ne_plus_proposer"]:
            etat["ne_plus_proposer"].append(theme)
            _ecrire(etat)


def noter_idee(idee):
    idee = re.sub(r"\s+", " ", str(idee or "")).strip()[:250]
    if not idee:
        return None
    if not IDEES.exists():
        IDEES.write_text("# Ce que Jarvis aimerait savoir faire\n\n"
                         "Des capacités qui lui manquent : à ajouter ensemble avec Claude Code, si tu le veux.\n\n",
                         encoding="utf-8")
    with open(IDEES, "a", encoding="utf-8") as f:
        f.write(f"- {idee} ({datetime.date.today():%d/%m/%Y})\n")
    return gagner("idee")


def pour_claude():
    """Ce qu'il relit au début de chaque conversation : ses leçons, sa fiche sur toi, ses routines."""
    morceaux = []
    lecons = lire_lecons()[-40:]
    if lecons:
        morceaux.append("Leçons que tu as tirées de ses réactions (applique-les toujours, la plus récente compte) :\n"
                        + "\n".join("- " + l for l in lecons))
    profil = dernier_profil()
    if profil:
        morceaux.append("Ta fiche sur lui, faite lors de ton dernier bilan :\n" + profil)
    routines = lire_routines()
    if routines:
        morceaux.append("Tes routines (lance-les avec lancer_routine quand il dit leur nom) : "
                        + " ; ".join(f"« {n} » ({r.get('description', '')})" for n, r in routines.items()))
    r = resume_niveau()
    morceaux.append(f"Ton niveau : {r['niveau']} ({r['titre']}), {r['xp']} points d'expérience.")
    return "\n\n".join(morceaux)


# --- Routines ------------------------------------------------------------------------------------

# Une routine ne peut enchaîner que des actions simples déjà autorisées : jamais d'envoi, de pilotage
# de l'écran, d'action libre ou de routine dans une routine.
INTERDITES_EN_ROUTINE = {"envoyer", "confirmer", "proposer", "prendre_les_commandes", "cliquer", "taper",
                         "touches", "defiler", "attendre", "creer_routine", "lancer_routine", "regarder_ecran", "mode_expert",
                         "brouillon_mail", "brouillon_imessage", "brouillon_whatsapp", "lire_fichier"}


def lire_routines():
    try:
        return json.loads(ROUTINES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def creer_routine(nom, etapes, description=""):
    import actions
    nom = re.sub(r"\s+", " ", str(nom or "")).strip().lower()[:40]
    if not nom:
        raise ValueError("il faut un nom à la routine")
    if not isinstance(etapes, list) or not 1 <= len(etapes) <= 6:
        raise ValueError("une routine a entre une et six étapes")
    propres = []
    for e in etapes:
        if not isinstance(e, dict):
            raise ValueError("étape illisible")
        action = str(e.get("action", ""))
        if action in INTERDITES_EN_ROUTINE or action not in actions.DESCRIPTIONS or not actions.autorisee(action):
            raise PermissionError(f"l'action « {action} » ne peut pas aller dans une routine")
        parametres = e.get("parametres") if isinstance(e.get("parametres"), dict) else {}
        propres.append({"action": action, "parametres": parametres})
    with VERROU:
        routines = lire_routines()
        if nom in routines:  # on garde l'ancienne version, on n'efface rien
            routines[f"{nom} (ancienne {datetime.date.today():%d/%m})"] = routines[nom]
        routines[nom] = {"etapes": propres, "description": str(description or "")[:150],
                         "creee": datetime.date.today().isoformat(), "lancee": 0}
        ROUTINES.write_text(json.dumps(routines, ensure_ascii=False, indent=1), encoding="utf-8")
    return gagner("routine")


def trouver_routine(nom):
    routines, cible = lire_routines(), _simple(nom)
    for n in routines:
        if _simple(n) == cible:
            return n
    for n in routines:
        if cible and (cible in _simple(n) or _simple(n) in cible) and "ancienne" not in n:
            return n
    return None


def lancer_routine(nom, annoncer):
    """Exécute chaque étape. Renvoie (ce qui a été fait, données à résumer)."""
    import actions
    trouve = trouver_routine(nom)
    if trouve is None:
        raise ValueError(f"je n'ai pas de routine « {nom} »")
    routine = lire_routines()[trouve]
    faits, donnees = [], {}
    for i, e in enumerate(routine["etapes"]):
        if e["action"] in INTERDITES_EN_ROUTINE:
            continue
        statut, contenu = actions.executer(e["action"], e["parametres"], annoncer)
        if statut == "donnees":
            donnees[f"etape_{i + 1}_{e['action']}"] = contenu
        elif statut in ("fait", "refus"):
            faits.append(contenu)
    with VERROU:
        routines = lire_routines()
        if trouve in routines:
            routines[trouve]["lancee"] = routines[trouve].get("lancee", 0) + 1
            ROUTINES.write_text(json.dumps(routines, ensure_ascii=False, indent=1), encoding="utf-8")
    noter_habitude("routine:" + trouve)
    return trouve, faits, donnees, gagner("routine_lancee")


# --- Habitudes et propositions spontanées ----------------------------------------------------------

THEMES_QUESTIONS = [
    ("revision", r"quiz|interroge|r[eé]vis|exercice|explique|contr[oô]le|devoir|cours|maths|svt|physique|histoire|anglais|fran[cç]ais"),
    ("vinted", r"vinted|vente|vendu|colis|annonce|b[eé]n[eé]f"),
    ("agenda", r"agenda|rendez-vous|calendrier|rappel|demain|semaine"),
    ("musique", r"musique|son|chanson|playlist"),
]


def theme_de(question):
    for theme, motif in THEMES_QUESTIONS:
        if re.search(motif, question, re.I):
            return theme
    return None


def noter_habitude(theme):
    """Le jour, l'heure et le thème d'une demande (jamais ce que tu as dit)."""
    if not theme:
        return
    maintenant = datetime.datetime.now()
    with VERROU:
        etat = lire_etat()
        etat["habitudes"] = (etat["habitudes"] + [[maintenant.date().isoformat(), maintenant.hour, theme]])[-400:]
        _ecrire(etat)


PROPOSITIONS = {
    "revision": ("C'est l'heure où tu révises d'habitude. On se fait un petit quiz ?",
                 ["Oui, un quiz", "Pas maintenant"]),
    "vinted": ("C'est l'heure où tu regardes Vinted d'habitude. Tu veux qu'on fasse le point sur tes ventes ?",
               ["Oui, on regarde", "Pas maintenant"]),
}


def proposition_du_moment():
    """Une proposition si c'est ton habitude à cette heure-ci (au moins 3 jours différents en 4 semaines)."""
    maintenant = datetime.datetime.now()
    if not 8 <= maintenant.hour < 22:
        return None
    etat = lire_etat()
    aujourd_hui = maintenant.date().isoformat()
    deja = etat["propositions"].get(aujourd_hui, [])
    if len(deja) >= 2:
        return None
    limite = (maintenant.date() - datetime.timedelta(days=28)).isoformat()
    jours = collections.defaultdict(set)
    for jour, heure, theme in etat["habitudes"]:
        if jour >= limite and heure == maintenant.hour and jour != aujourd_hui:
            jours[theme].add(jour)
    # Déjà fait aujourd'hui à cette heure-ci ? Inutile de le proposer.
    faits_aujourdhui = {t for j, h, t in etat["habitudes"] if j == aujourd_hui}
    for theme, js in sorted(jours.items(), key=lambda x: -len(x[1])):
        if len(js) < 3 or theme in deja or theme in faits_aujourdhui or theme in etat["ne_plus_proposer"]:
            continue
        if theme.startswith("routine:"):
            nom = theme.split(":", 1)[1]
            if nom not in lire_routines():
                continue
            phrase, boutons = (f"C'est l'heure de ta routine « {nom} ». Je la lance ?",
                               ["Oui, lance-la", "Pas maintenant"])
        elif theme in PROPOSITIONS:
            phrase, boutons = PROPOSITIONS[theme]
        else:
            continue
        with VERROU:
            etat = lire_etat()
            etat["propositions"] = {aujourd_hui: etat["propositions"].get(aujourd_hui, []) + [theme]}
            _ecrire(etat)
        return theme, phrase, boutons
    return None


# --- Bilan de la semaine ---------------------------------------------------------------------------

def dernier_profil():
    if not PROFIL.exists():
        return ""
    texte = PROFIL.read_text(encoding="utf-8")
    morceaux = texte.split("\n## Profil du ")
    return ("## Profil du " + morceaux[-1]).strip()[:3000] if len(morceaux) > 1 else ""


def semaine_actuelle():
    annee, semaine, _ = datetime.date.today().isocalendar()
    return f"{annee}-S{semaine:02d}"


def bilan_a_faire():
    """Le dimanche à partir de 18 h (ou le lundi s'il était éteint), une fois par semaine."""
    maintenant = datetime.datetime.now()
    jour = maintenant.weekday()
    if not ((jour == 6 and maintenant.hour >= 18) or jour == 0):
        return False
    if jour == 0:  # lundi : le bilan de la semaine qui vient de finir
        annee, semaine, _ = (maintenant.date() - datetime.timedelta(days=1)).isocalendar()
        cle = f"{annee}-S{semaine:02d}"
    else:
        cle = semaine_actuelle()
    return lire_etat()["dernier_bilan"] != cle and cle


def journal_de_la_semaine():
    """Les actions de la semaine, comptées (le journal ne contient jamais le texte des messages)."""
    import actions
    debut = (datetime.date.today() - datetime.timedelta(days=7)).isoformat()
    compte = collections.Counter()
    echecs = collections.Counter()
    try:
        for ligne in Path(actions.JOURNAL).read_text(encoding="utf-8").splitlines():
            morceaux = [m.strip() for m in ligne.split("|")]
            if len(morceaux) < 4 or morceaux[0][:10] < debut:
                continue
            nom = morceaux[2].split(" ", 1)[0]
            compte[(morceaux[1], nom)] += 1
            if morceaux[1] in ("ECHEC", "REFUS"):
                echecs[f"{nom} : {morceaux[3][:80]}"] += 1
    except OSError:
        pass
    return {"actions": {f"{s} {n}": c for (s, n), c in compte.most_common(25)},
            "echecs": dict(echecs.most_common(8))}


def enregistrer_bilan(cle, profil, lecons, idees):
    if profil:
        if not PROFIL.exists():
            PROFIL.write_text("# La fiche que Jarvis se fait de toi\n\nUne nouvelle fiche chaque semaine, "
                              "ajoutée à la suite (les anciennes restent).\n", encoding="utf-8")
        with open(PROFIL, "a", encoding="utf-8") as f:
            f.write(f"\n## Profil du {datetime.date.today():%d/%m/%Y}\n\n{str(profil).strip()[:2500]}\n")
        try:  # la fiche de la semaine, aussi dans Obsidian (Jarvis/Profil.md)
            import actions
            m = actions.obsidian()
            if m:
                (m.RACINE / "Profil.md").write_text(
                    f"# Ma fiche sur toi\n\nRefaite chaque dimanche (les anciennes restent dans profil.md). "
                    f"Retour à l'[[Accueil]].\n\n## Semaine du {datetime.date.today():%d/%m/%Y}\n\n"
                    f"{str(profil).strip()[:2500]}\n", encoding="utf-8")
        except Exception:
            pass
    niveaux = [ajouter_lecon(l) for l in (lecons or [])[:4]] + [noter_idee(i) for i in (idees or [])[:3]]
    with VERROU:
        etat = lire_etat()
        etat["dernier_bilan"] = cle
        etat["semaine_passee"] = etat["semaine"]
        etat["semaine"] = {}
        _ecrire(etat)
    niveaux.append(gagner("bilan"))
    return max([n for n in niveaux if n] or [0]) or None
