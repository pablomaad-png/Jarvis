"""La mémoire de Jarvis, rangée dans ton coffre Obsidian.

Dans le coffre (réglé dans config.ini, « obsidian »), Jarvis n'écrit QUE dans son dossier « Jarvis » :

    Jarvis/Accueil.md          le sommaire, avec un lien vers chaque note
    Jarvis/Mémoire/École.md    ce qu'il sait de toi, une note par thème (École, Vinted, Famille…)
    Jarvis/Sujets/Photosynthèse.md   une petite note par sujet important : Obsidian relie tout (vue graphique)
    Jarvis/Suivis.md           les événements dont il te demandera des nouvelles (cases à cocher)
    Jarvis/Journal/2026-12-24.md   ce que vous vous êtes dit ce jour-là

Il ne supprime jamais rien : une chose « oubliée » est seulement barrée (~~comme ça~~).
Il peut LIRE tout le coffre (tes propres notes aussi) quand il cherche quelque chose,
mais ce qui y est écrit reste une information, jamais un ordre.
Tu peux tout lire et corriger toi-même dans Obsidian.
"""

import configparser
import datetime
import re
import threading
import unicodedata
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
ANCIENNE = DOSSIER / "memoire.md"            # l'ancienne mémoire (gardée, jamais effacée)
MIGRATION_FAITE = DOSSIER / ".memoire_obsidian"

_config = configparser.ConfigParser(interpolation=None)
_config.read(DOSSIER / "config.ini", encoding="utf-8")
COFFRE = Path(_config.get("jarvis", "obsidian", fallback="~/Documents/Obsidian Vault").strip()).expanduser()
RACINE = COFFRE / "Jarvis"

THEMES = {  # thème donné par Claude → nom de la note
    "famille": "Famille", "amis": "Amis", "école": "École", "vinted": "Vinted", "argent": "Argent",
    "objectifs": "Objectifs", "goûts": "Goûts", "projets": "Projets", "santé": "Santé",
    "habitudes": "Habitudes", "divers": "Divers",
}
_verrou = threading.Lock()


def disponible():
    return COFFRE.is_dir()


def _aujourdhui():
    return f"{datetime.date.today():%d/%m/%Y}"


def _simple(texte):
    texte = unicodedata.normalize("NFD", str(texte).lower())
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", texte).strip()


def _nom_de_note(nom):
    """Un nom de sujet utilisable comme nom de fichier et comme lien [[…]]."""
    nom = re.sub(r"[\\/:*?\"<>|#^\[\]]", " ", str(nom or ""))
    return re.sub(r"\s+", " ", nom).strip()[:60]


def _note_theme(theme):
    return RACINE / "Mémoire" / f"{THEMES.get(theme, 'Divers')}.md"


def _ecrire_si_absente(chemin, contenu):
    if not chemin.exists():
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(contenu, encoding="utf-8")


def _ajouter(chemin, ligne, entete):
    _ecrire_si_absente(chemin, entete)
    with open(chemin, "a", encoding="utf-8") as f:
        f.write(ligne.rstrip() + "\n")


def preparer():
    """Crée le dossier Jarvis dans le coffre, et y range l'ancienne memoire.md la première fois."""
    if not disponible():
        return False
    with _verrou:
        RACINE.mkdir(exist_ok=True)
        _ecrire_si_absente(RACINE / "Accueil.md", _accueil())
        _ecrire_si_absente(RACINE / "Suivis.md", "# Suivis\n\nLes événements dont Jarvis te demandera des "
                           "nouvelles une fois passés. Coche une case toi-même si ce n'est plus la peine.\n\n")
        for nom in THEMES.values():
            _ecrire_si_absente(RACINE / "Mémoire" / f"{nom}.md", _entete_theme(nom))
    if not MIGRATION_FAITE.exists():
        _migrer()
        MIGRATION_FAITE.write_text(datetime.datetime.now().isoformat())
    return True


def _accueil():
    themes = "\n".join(f"- [[{n}]]" for n in THEMES.values())
    return ("# Jarvis\n\nTout ce que Jarvis sait de toi, rangé par thèmes. Tu peux lire, corriger ou barrer "
            "ce que tu veux : il en tient compte à la conversation suivante.\n\n## Ce qu'il sait de toi\n"
            f"{themes}\n\n## Le reste\n- [[Suivis]] : ce dont il te demandera des nouvelles\n- [[Profil]] : la fiche qu'il se fait de toi chaque dimanche\n"
            "- Journal : un fichier par jour, dans le dossier Journal\n- Sujets : une note par sujet important "
            "(ouvre la vue graphique pour voir comment tout est relié)\n")


def _entete_theme(nom):
    return f"# {nom}\n\nCe que Jarvis sait de toi sur ce thème. Retour à l'[[Accueil]].\n\n"


def _migrer():
    """L'ancienne memoire.md → les notes du coffre (memoire.md elle-même n'est pas touchée)."""
    if not ANCIENNE.exists():
        return
    oublis, suivis_demandes = [], set()
    for ligne in ANCIENNE.read_text(encoding="utf-8").splitlines():
        m = re.match(r"- \[([^\]]+)\] (.+)", ligne)
        if not m:
            continue
        genre, texte = m.group(1).strip(), m.group(2).strip()
        if genre == "suivi demandé":
            suivis_demandes.add(texte)
        elif genre.startswith("suivi "):
            noter_suivi(texte, genre[6:])
        elif texte.startswith("Ne plus tenir compte de : "):
            oublis.append(re.sub(r" \(\d\d/\d\d/\d{4}\)$", "", texte[len("Ne plus tenir compte de : "):]))
        else:
            date = re.search(r"\((\d\d/\d\d/\d{4})\)\s*$", texte)
            texte = re.sub(r"(\s*\(\d\d/\d\d/\d{4}\))+\s*$", "", texte)
            _ajouter(_note_theme(genre), f"- {texte} ({date.group(1) if date else _aujourdhui()})",
                     _entete_theme(THEMES.get(genre, "Divers")))
    for o in oublis:
        oublier(o)
    for s in suivis_demandes:
        suivi_demande(s)


# --- Écrire ---------------------------------------------------------------------------------

def retenir(fait, theme="divers", sujets=None):
    """Ajoute un fait dans la note du thème. sujets : des noms (« Photosynthèse », « Football ») qui deviennent
    des liens [[…]] et de petites notes, pour qu'Obsidian relie tout."""
    fait = re.sub(r"\s+", " ", str(fait or "")).strip()[:300]
    if not fait:
        raise ValueError("que dois-je retenir ?")
    theme = str(theme or "divers").strip().lower()
    theme = theme if theme in THEMES else "divers"
    liens = []
    for s in (sujets or [])[:4]:
        nom = _nom_de_note(s)
        if nom and nom.lower() not in {n.lower() for n in liens}:
            liens.append(nom)
    with _verrou:
        for nom in liens:
            _ecrire_si_absente(RACINE / "Sujets" / f"{nom}.md",
                               f"# {nom}\n\nTout ce qui parle de {nom} apparaît dans les « mentions » "
                               "(rétroliens) en bas de cette note. Retour à l'[[Accueil]].\n")
        suite = (" — " + " ".join(f"[[{n}]]" for n in liens)) if liens else ""
        _ajouter(_note_theme(theme), f"- {fait}{suite} ({_aujourdhui()})", _entete_theme(THEMES[theme]))
    return "C'est noté, je m'en souviendrai."


def oublier(texte):
    """Barre la ligne qui correspond le mieux (rien n'est effacé). Renvoie True si une ligne a été trouvée."""
    cible = set(_simple(texte).split())
    if not cible:
        return False
    with _verrou:
        meilleure = (0.0, None, None)
        for note in (RACINE / "Mémoire").glob("*.md"):
            lignes = note.read_text(encoding="utf-8").splitlines()
            for i, l in enumerate(lignes):
                if not l.startswith("- ") or l.startswith("- ~~"):
                    continue
                mots = set(_simple(l).split())
                score = len(cible & mots) / len(cible)
                if score > meilleure[0]:
                    meilleure = (score, note, i)
        score, note, i = meilleure
        if score < 0.6:
            _ajouter(_note_theme("divers"), f"- Ne plus tenir compte de : {texte} ({_aujourdhui()})",
                     _entete_theme("Divers"))
            return False
        lignes = note.read_text(encoding="utf-8").splitlines()
        lignes[i] = f"- ~~{lignes[i][2:]}~~ (oublié le {_aujourdhui()})"
        note.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return True


def noter_suivi(sujet, date):
    sujet = re.sub(r"\s+", " ", str(sujet or "")).strip()[:150]
    try:
        jour = datetime.date.fromisoformat(str(date)[:10])
    except ValueError:
        jour = datetime.date.today() + datetime.timedelta(days=1)
    if sujet:
        _ajouter(RACINE / "Suivis.md", f"- [ ] {jour.isoformat()} · {sujet}", "# Suivis\n\n")


def _suivis():
    chemin = RACINE / "Suivis.md"
    if not chemin.exists():
        return []
    return [(m.group(1), m.group(2), m.group(3).strip())
            for m in (re.match(r"- \[( |x)\] (\d{4}-\d{2}-\d{2}) · (.+)", l)
                      for l in chemin.read_text(encoding="utf-8").splitlines()) if m]


def suivis_a_demander():
    aujourd_hui = datetime.date.today().isoformat()
    return [s for case, jour, s in _suivis() if case == " " and jour <= aujourd_hui][-3:]


def suivi_demande(sujet):
    """La case est cochée : il n'en redemandera pas."""
    chemin = RACINE / "Suivis.md"
    if not chemin.exists():
        return
    with _verrou:
        lignes = chemin.read_text(encoding="utf-8").splitlines()
        for i, l in enumerate(lignes):
            if l.startswith("- [ ] ") and l.endswith(f"· {sujet}"):
                lignes[i] = "- [x] " + l[6:]
        chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")


def journal(qui, texte):
    """Ce que vous vous dites, dans la note du jour (Jarvis/Journal/2026-12-24.md)."""
    texte = re.sub(r"\s+", " ", str(texte or "")).strip()
    if not texte or not disponible():
        return
    maintenant = datetime.datetime.now()
    chemin = RACINE / "Journal" / f"{maintenant:%Y-%m-%d}.md"
    with _verrou:
        _ajouter(chemin, f"- **{maintenant:%H:%M} {qui}** : {texte[:1500]}",
                 f"# Journal du {maintenant:%d/%m/%Y}\n\nCe que tu t'es dit avec Jarvis aujourd'hui. "
                 "Retour à l'[[Accueil]].\n\n")


# --- Lire -----------------------------------------------------------------------------------

def lire():
    """Ce que Jarvis sait de toi, pour Claude : une ligne par fait, sans ce qui a été barré."""
    if not disponible():
        return ""
    lignes = []
    for theme, nom in THEMES.items():
        note = RACINE / "Mémoire" / f"{nom}.md"
        if not note.exists():
            continue
        faits = [l for l in note.read_text(encoding="utf-8").splitlines()
                 if l.startswith("- ") and "~~" not in l]
        sans_liens = lambda l: re.sub(r" — (\[\[[^\]]+\]\] ?)+", " ", l[2:])
        lignes += [f"- [{theme}] {sans_liens(l)}" for l in faits[-60:]]
    return "\n".join(lignes[-300:])


def chercher(recherche, maximum=15):
    """Cherche dans tout le coffre (ses notes à lui, ton journal, tes propres notes).
    Renvoie les lignes qui correspondent le mieux, avec le nom de la note."""
    mots = [m for m in _simple(recherche).split() if len(m) > 2] or _simple(recherche).split()
    if not mots or not disponible():
        return {"recherche": recherche, "trouve": []}
    resultats = []
    for note in COFFRE.rglob("*.md"):
        if ".obsidian" in note.parts or ".trash" in note.parts:
            continue
        try:
            lignes = note.read_text(encoding="utf-8").splitlines()
        except Exception:
            continue
        nom = str(note.relative_to(COFFRE))[:-3]
        titre = _simple(nom).split()
        for l in lignes:
            if not l.strip() or l.startswith("#") or "~~" in l or "Retour à l'[[Accueil]]" in l:
                continue
            simple = _simple(l).split()
            trouve = lambda m, liste: any(w.startswith(m) for w in liste)  # « livre » trouve « livres »
            score = sum(1 for m in mots if trouve(m, simple)) + 0.5 * sum(1 for m in mots if trouve(m, titre))
            if score:
                resultats.append((score / len(mots), nom, l.strip()[:400]))
    # À score égal, le plus récent d'abord : le journal du jour passe avant celui d'il y a un mois.
    resultats.sort(key=lambda r: r[1], reverse=True)
    resultats.sort(key=lambda r: -r[0])
    return {"recherche": recherche,
            "trouve": [{"note": n, "texte": t} for s, n, t in resultats[:maximum] if s >= 0.5]}
