"""L'assistant Vinted : ton stock, de l'achat à la vente, et ses bilans.

    vinted.json                              l'état du stock (dans le dossier de Jarvis)
    Obsidian : Jarvis/Vinted/Stock.md        le tableau du stock, refait à chaque changement
    Obsidian : Jarvis/Vinted/Annonces/ART-001 Levi's 501.md   l'annonce écrite par Jarvis, prête à copier

Statuts d'un article : acheté → lavage → photos → en vente → vendu (ou « gardé »).
Rien n'est jamais supprimé ; Jarvis ne publie ni n'envoie rien sur Vinted : c'est toi qui le fais.
"""

import datetime
import json
import re
import threading
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
FICHIER = DOSSIER / "vinted.json"
STATUTS = ("acheté", "lavage", "photos", "en vente", "vendu", "gardé")
_verrou = threading.Lock()


def _lire():
    try:
        return json.loads(FICHIER.read_text(encoding="utf-8"))
    except Exception:
        return {"articles": [], "prochain_numero": 1}


def _ecrire(etat):
    FICHIER.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")


def _nombre(v):
    if v in (None, ""):
        return None
    try:
        return round(float(str(v).replace(",", ".").replace("€", "").strip()), 2)
    except ValueError:
        return None


def _statut(v):
    v = str(v or "").strip().lower().replace("é", "e")
    for s in STATUTS:
        if v and (v in s.replace("é", "e") or s.replace("é", "e").startswith(v)):
            return s
    if v in ("vente", "publie", "en ligne"):
        return "en vente"
    return None


def article(code="", **champs):
    """Crée un article (sans code) ou met à jour celui qui porte ce code. Renvoie l'article."""
    aujourdhui = datetime.date.today().isoformat()
    with _verrou:
        etat = _lire()
        a = next((x for x in etat["articles"] if code and x["code"].lower() == str(code).strip().lower()), None)
        if a is None:
            if code:  # un code que tu as donné toi-même : on le garde
                nouveau = str(code).strip().upper()[:12]
            else:
                nouveau = f"ART-{etat['prochain_numero']:03d}"
                etat["prochain_numero"] += 1
            a = {"code": nouveau, "titre": "", "marque": "", "taille": "", "etat": "", "prix_achat": None,
                 "date_achat": aujourdhui, "statut": "acheté", "prix_annonce": None, "prix_vendu": None,
                 "date_mise_en_vente": None, "date_vente": None, "frais": None, "notes": "", "historique": []}
            etat["articles"].append(a)
        for cle in ("titre", "marque", "taille", "etat", "notes"):
            if champs.get(cle):
                a[cle] = str(champs[cle]).strip()[:200]
        for cle in ("prix_achat", "prix_annonce", "prix_vendu", "frais"):
            n = _nombre(champs.get(cle))
            if n is not None:
                a[cle] = n
        statut = _statut(champs.get("statut")) or ("vendu" if _nombre(champs.get("prix_vendu")) is not None else None)
        if statut and statut != a["statut"]:
            a["historique"].append([aujourdhui, a["statut"], statut])
            a["statut"] = statut
            if statut == "en vente" and not a["date_mise_en_vente"]:
                a["date_mise_en_vente"] = aujourdhui
            if statut == "vendu":
                a["date_vente"] = aujourdhui
        elif statut == "en vente" and not a["date_mise_en_vente"]:
            a["date_mise_en_vente"] = aujourdhui
        _ecrire(etat)
    if champs.get("annonce"):
        _ranger_annonce(a, str(champs["annonce"]))
    _miroir()
    return a


def benefice(a):
    if a.get("prix_vendu") is None:
        return None
    return round(a["prix_vendu"] - (a.get("prix_achat") or 0) - (a.get("frais") or 0), 2)


def bilan(jours=None, debut=None, fin=None):
    """Ventes, chiffre d'affaires et bénéfice sur une période ; ce qui dort ; ce qui marche le mieux."""
    aujourd_hui = datetime.date.today()
    fin = fin or aujourd_hui
    debut = debut or (aujourd_hui - datetime.timedelta(days=jours) if jours else datetime.date(2000, 1, 1))
    articles = _lire()["articles"]
    vendus = [a for a in articles if a["statut"] == "vendu" and a.get("date_vente")
              and debut.isoformat() <= a["date_vente"] <= fin.isoformat()]
    ca = round(sum(a.get("prix_vendu") or 0 for a in vendus), 2)
    profit = round(sum(benefice(a) or 0 for a in vendus), 2)
    en_vente = [a for a in articles if a["statut"] == "en vente"]
    dorment = []
    for a in en_vente:
        depuis = (aujourd_hui - datetime.date.fromisoformat(a.get("date_mise_en_vente") or a["date_achat"])).days
        if depuis >= 21:
            dorment.append({"code": a["code"], "titre": a["titre"], "depuis_jours": depuis, "prix": a.get("prix_annonce")})
    marques = {}
    for a in (x for x in articles if x["statut"] == "vendu"):
        m = marques.setdefault(a.get("marque") or "sans marque", {"ventes": 0, "benefice": 0.0})
        m["ventes"] += 1
        m["benefice"] = round(m["benefice"] + (benefice(a) or 0), 2)
    delais = [(datetime.date.fromisoformat(a["date_vente"]) - datetime.date.fromisoformat(a.get("date_mise_en_vente") or a["date_achat"])).days
              for a in articles if a["statut"] == "vendu" and a.get("date_vente")]
    stock = {s: sum(1 for a in articles if a["statut"] == s) for s in STATUTS}
    immobilise = round(sum(a.get("prix_achat") or 0 for a in articles if a["statut"] not in ("vendu", "gardé")), 2)
    return {"periode": f"du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}" if jours or debut.year > 2000 else "depuis le début",
            "ventes": len(vendus), "chiffre_affaires": ca, "benefice": profit,
            "benefice_moyen": round(profit / len(vendus), 2) if vendus else None,
            "stock_par_statut": stock, "argent_immobilise_dans_le_stock": immobilise,
            "articles_qui_dorment": sorted(dorment, key=lambda d: -d["depuis_jours"])[:8],
            "marques_qui_marchent": sorted(marques.items(), key=lambda m: -m[1]["benefice"])[:5],
            "jours_moyens_avant_vente": round(sum(delais) / len(delais), 1) if delais else None,
            "ventes_sur_12_mois": ventes_12_mois(articles)}


def ventes_12_mois(articles):
    """Le nombre de ventes et le chiffre d'affaires des 12 derniers mois (les plateformes doivent déclarer aux impôts
    les vendeurs qui dépassent 30 ventes ou 2 000 € dans l'année : règle européenne DAC7)."""
    depuis = (datetime.date.today() - datetime.timedelta(days=365)).isoformat()
    vendus = [a for a in articles if a["statut"] == "vendu" and (a.get("date_vente") or "") >= depuis]
    return {"ventes": len(vendus), "chiffre_affaires": round(sum(a.get("prix_vendu") or 0 for a in vendus), 2)}


def stock(statut=""):
    s = _statut(statut)
    articles = [a for a in _lire()["articles"] if not s or a["statut"] == s]
    return [{k: a.get(k) for k in ("code", "titre", "marque", "taille", "statut", "prix_achat", "prix_annonce",
                                    "prix_vendu", "date_mise_en_vente")} for a in articles][-60:]


# --- Dans Obsidian -----------------------------------------------------------------------------

def _racine():
    try:
        import actions
        m = actions.obsidian()
        return m.RACINE if m else None
    except Exception:
        return None


def _nom_fichier(a):
    titre = re.sub(r"[\\/:*?\"<>|#^\[\]]", " ", a.get("titre") or "article").strip()[:50]
    return f"{a['code']} {titre}".strip()


def _ranger_annonce(a, texte):
    racine = _racine()
    if racine is None:
        return
    chemin = racine / "Vinted" / "Annonces" / f"{_nom_fichier(a)}.md"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    entete = (f"# {a['code']} · {a.get('titre') or 'Article'}\n\n*Annonce écrite par Jarvis le "
              f"{datetime.date.today():%d/%m/%Y}* · [[Stock]] · [[Accueil]]\n\n")
    if chemin.exists():
        with open(chemin, "a", encoding="utf-8") as f:
            f.write(f"\n## Nouvelle version du {datetime.date.today():%d/%m/%Y}\n\n{texte.strip()}\n")
    else:
        chemin.write_text(entete + texte.strip() + "\n", encoding="utf-8")


def _miroir():
    racine = _racine()
    if racine is None:
        return
    articles = _lire()["articles"]
    euros = lambda v: "" if v is None else f"{v:.2f} €".replace(".", ",")
    b = bilan()
    lignes = ["# Stock Vinted", "",
              f"Retour à l'[[Accueil]]. Tenu à jour par Jarvis : dis-lui « j'ai vendu ART-001 à 25 euros » "
              f"ou « ART-002 est au lavage ».", "",
              f"**{b['ventes']} ventes · {euros(b['chiffre_affaires'])} de ventes · {euros(b['benefice'])} de bénéfice** "
              f"· {euros(b['argent_immobilise_dans_le_stock'])} dans le stock", ""]
    for statut in STATUTS:
        groupe = [a for a in articles if a["statut"] == statut]
        if not groupe:
            continue
        lignes += [f"## {statut.capitalize()} ({len(groupe)})", "",
                   "| Code | Article | Taille | Achat | Annonce | Vendu | Bénéfice |", "|---|---|---|---|---|---|---|"]
        for a in groupe:
            annonce = racine / "Vinted" / "Annonces" / f"{_nom_fichier(a)}.md"
            nom = f"[[{_nom_fichier(a)}\\|{a.get('titre') or a['code']}]]" if annonce.exists() else (a.get("titre") or "")
            marque = f" ({a['marque']})" if a.get("marque") else ""
            lignes.append(f"| {a['code']} | {nom}{marque} | {a.get('taille') or ''} | {euros(a.get('prix_achat'))} | "
                          f"{euros(a.get('prix_annonce'))} | {euros(a.get('prix_vendu'))} | {euros(benefice(a))} |")
        lignes.append("")
    chemin = racine / "Vinted" / "Stock.md"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")
