"""Le prof particulier : des fiches qui reviennent au bon moment, et des cours rangés dans Obsidian.

Révision espacée (la méthode des boîtes de Leitner) : chaque fiche est une question avec sa réponse.
- Réussie : elle passe dans la boîte suivante et revient plus tard (1, 3, 7, 14 puis 30 jours).
- Ratée : elle retourne dans la boîte 1 et revient demain.
Ce qu'on revoit juste avant de l'oublier reste gravé : c'est la façon la plus efficace de retenir.

Fichiers :
    revisions.json                         l'état des fiches (dans le dossier de Jarvis)
    Obsidian : Jarvis/Révisions/Maths.md   les fiches de chaque matière, que tu peux relire
    Obsidian : Jarvis/Cours/Maths/Vecteurs.md   les cours expliqués par Jarvis, pour relire plus tard
Rien n'est jamais supprimé.
"""

import datetime
import json
import re
import threading
import unicodedata
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
FICHIER = DOSSIER / "revisions.json"
INTERVALLES = {1: 1, 2: 3, 3: 7, 4: 14, 5: 30}  # boîte → jours avant de revoir la fiche
_verrou = threading.Lock()


def _simple(texte):
    texte = unicodedata.normalize("NFD", str(texte).lower())
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", texte).strip()


def _matiere(nom):
    nom = re.sub(r"[\\/:*?\"<>|#^\[\]]", " ", str(nom or "Divers")).strip()[:40] or "Divers"
    return nom[:1].upper() + nom[1:]


def _lire():
    try:
        return json.loads(FICHIER.read_text(encoding="utf-8"))
    except Exception:
        return {"fiches": [], "prochain_id": 1}


def _ecrire(etat):
    FICHIER.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")


def _aujourdhui():
    return datetime.date.today()


def ajouter(matiere, question, reponse, chapitre=""):
    """Une nouvelle fiche (si la même question existe déjà, on ne la double pas). Renvoie son numéro."""
    question = re.sub(r"\s+", " ", str(question or "")).strip()[:300]
    reponse = re.sub(r"\s+", " ", str(reponse or "")).strip()[:500]
    if not question or not reponse:
        return None
    with _verrou:
        etat = _lire()
        cle = _simple(question)
        for f in etat["fiches"]:
            if _simple(f["question"]) == cle:
                return f["id"]
        fiche = {"id": etat["prochain_id"], "matiere": _matiere(matiere), "chapitre": str(chapitre or "")[:60],
                 "question": question, "reponse": reponse, "boite": 1,
                 "prochaine": (_aujourdhui() + datetime.timedelta(days=1)).isoformat(),
                 "creee": _aujourdhui().isoformat(), "historique": []}
        etat["fiches"].append(fiche)
        etat["prochain_id"] += 1
        _ecrire(etat)
    _miroir(fiche["matiere"])
    return fiche["id"]


def resultat(numero, reussi):
    """Il a répondu à une fiche : elle avance (réussie) ou repart au début (ratée)."""
    with _verrou:
        etat = _lire()
        fiche = next((f for f in etat["fiches"] if f["id"] == int(numero)), None)
        if fiche is None:
            return None
        fiche["boite"] = min(5, fiche["boite"] + 1) if reussi else 1
        fiche["prochaine"] = (_aujourdhui() + datetime.timedelta(days=INTERVALLES[fiche["boite"]])).isoformat()
        fiche["historique"].append([_aujourdhui().isoformat(), bool(reussi)])
        fiche["historique"] = fiche["historique"][-20:]
        _ecrire(etat)
    _miroir(fiche["matiere"])
    return fiche


def a_revoir(matiere="", maximum=12):
    """Les fiches dont c'est le jour (les plus en retard d'abord)."""
    jour = _aujourdhui().isoformat()
    cible = _simple(matiere)
    fiches = [f for f in _lire()["fiches"] if f["prochaine"] <= jour
              and (not cible or cible in _simple(f["matiere"]) or cible in _simple(f["chapitre"]))]
    fiches.sort(key=lambda f: (f["prochaine"], f["boite"]))
    return fiches[:maximum]


def statistiques():
    fiches, jour = _lire()["fiches"], _aujourdhui().isoformat()
    par_matiere = {}
    for f in fiches:
        m = par_matiere.setdefault(f["matiere"], {"fiches": 0, "a_revoir": 0, "maitrisees": 0})
        m["fiches"] += 1
        m["a_revoir"] += f["prochaine"] <= jour
        m["maitrisees"] += f["boite"] >= 4
    # Les fiches les plus souvent ratées : ses vrais points faibles
    ratees = sorted((f for f in fiches if any(not ok for _, ok in f["historique"])),
                    key=lambda f: -sum(1 for _, ok in f["historique"] if not ok))[:5]
    return {"total": len(fiches), "a_revoir": sum(m["a_revoir"] for m in par_matiere.values()),
            "maitrisees": sum(m["maitrisees"] for m in par_matiere.values()), "par_matiere": par_matiere,
            "souvent_ratees": [f"{f['matiere']} : {f['question']}" for f in ratees]}


# --- Dans Obsidian -----------------------------------------------------------------------------

def _racine():
    try:
        import actions
        m = actions.obsidian()
        return m.RACINE if m else None
    except Exception:
        return None


def _miroir(matiere):
    """La note Révisions/<Matière>.md, refaite à chaque changement (c'est une copie lisible de revisions.json)."""
    racine = _racine()
    if racine is None:
        return
    fiches = [f for f in _lire()["fiches"] if f["matiere"] == matiere]
    etoiles = lambda b: "●" * b + "○" * (5 - b)
    lignes = [f"# Révisions · {matiere}", "",
              "Les fiches que Jarvis te fait réviser. Les ronds pleins montrent à quel point tu la maîtrises : "
              "une fiche réussie revient de plus en plus tard, une fiche ratée revient demain. "
              "Retour à l'[[Accueil]].", "",
              "| Maîtrise | Question | Réponse | À revoir le |", "|---|---|---|---|"]
    for f in sorted(fiches, key=lambda f: f["prochaine"]):
        nettoie = lambda t: str(t).replace("|", "/")
        lignes.append(f"| {etoiles(f['boite'])} | {nettoie(f['question'])} | {nettoie(f['reponse'])} | "
                      f"{datetime.date.fromisoformat(f['prochaine']):%d/%m} |")
    chemin = racine / "Révisions" / f"{matiere}.md"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")


def ranger_cours(matiere, chapitre, contenu):
    """Le cours qu'il vient d'expliquer, rangé dans Obsidian (un ajout à la suite si la note existe déjà)."""
    racine = _racine()
    contenu = str(contenu or "").strip()[:6000]
    if racine is None or not contenu:
        return None
    matiere, chapitre = _matiere(matiere), _matiere(chapitre or "Notions")
    chemin = racine / "Cours" / matiere / f"{chapitre}.md"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    date = f"{_aujourdhui():%d/%m/%Y}"
    with _verrou:
        if chemin.exists():
            with open(chemin, "a", encoding="utf-8") as f:
                f.write(f"\n## Complément du {date}\n\n{contenu}\n")
        else:
            chemin.write_text(f"# {chapitre}\n\n*{matiere} · expliqué par Jarvis le {date}* · "
                              f"[[Révisions/{matiere}|ses fiches]] · [[Accueil]]\n\n{contenu}\n", encoding="utf-8")
    return chemin
