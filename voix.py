"""Reconnaître ta voix, entièrement sur le Mac (rien ne part sur internet).

Une seule fois, tu lis quelques phrases : Jarvis en tire une « empreinte » de ta voix
(256 nombres, rangés dans empreinte_voix.npy ; aucun son n'est gardé).
Ensuite, chaque fois que Jarvis entend parler, il compare : si ce n'est pas toi
(la télé, des gens autour), il fait comme s'il n'avait rien entendu.

Modèle : WeSpeaker ResNet34 (entraîné sur VoxCeleb, des milliers de voix de toutes les langues),
lancé avec onnxruntime.
"""

import threading
from pathlib import Path

import numpy as np

DOSSIER = Path(__file__).resolve().parent
MODELE = DOSSIER / "modeles_voix" / "wespeaker_resnet34.onnx"
FICHIER_EMPREINTE = DOSSIER / "empreinte_voix.npy"
FREQUENCE = 16000

# Ressemblance (de -1 à 1) entre une voix entendue et ton empreinte.
# Mesuré en vraie conversation : la bonne voix entre 0,52 et 0,73 ; la télé et d'autres voix sous 0,3.
SEUIL = 0.45          # au-dessus : c'est toi
SEUIL_COURT = 0.40    # pour un son court (moins de 1,2 s de voix), plus difficile à reconnaître
SEUIL_SUR_AUTRE = 0.32  # en dessous : sûrement quelqu'un d'autre. Entre les deux : « pas sûr », il écoute quand même
SEUIL_AFFINER = 0.60    # au-dessus, sur une longue phrase : l'empreinte apprend un peu de ce son (micro, pièce…)

_verrou = threading.Lock()
_session = None
_empreinte = None


def disponible():
    return MODELE.exists()


def empreinte_enregistree():
    return FICHIER_EMPREINTE.exists()


def _charger():
    global _session, _empreinte
    with _verrou:
        if _session is None:
            import onnxruntime as ort
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.log_severity_level = 3
            _session = ort.InferenceSession(str(MODELE), options, providers=["CPUExecutionProvider"])
        if _empreinte is None and FICHIER_EMPREINTE.exists():
            _empreinte = np.load(FICHIER_EMPREINTE)
    return _session


def seulement_la_voix(son):
    """Garde seulement les moments où quelqu'un parle (les silences et bruits brouillent l'empreinte)."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    morceaux = get_speech_timestamps(son, VadOptions(threshold=0.5, min_speech_duration_ms=120,
                                                     min_silence_duration_ms=150, speech_pad_ms=60))
    if not morceaux:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate([son[m["start"]:m["end"]] for m in morceaux]).astype(np.float32)


def vecteur(son, deja_nettoye=False):
    """L'empreinte d'un morceau de son (16 000 Hz, nombres entre -1 et 1), ou None s'il n'y a pas de voix."""
    import kaldi_native_fbank as knf
    son = np.asarray(son, dtype=np.float32).reshape(-1)
    if not deja_nettoye:
        son = seulement_la_voix(son)
    if len(son) < FREQUENCE * 0.5:
        return None
    options = knf.FbankOptions()
    options.frame_opts.dither = 0
    options.frame_opts.samp_freq = FREQUENCE
    options.mel_opts.num_bins = 80
    fbank = knf.OnlineFbank(options)
    fbank.accept_waveform(FREQUENCE, (son * 32768).tolist())  # le modèle attend des nombres « 16 bits »
    fbank.input_finished()
    trames = np.array([fbank.get_frame(i) for i in range(fbank.num_frames_ready)], dtype=np.float32)
    trames -= trames.mean(axis=0, keepdims=True)
    v = _charger().run(None, {"feats": trames[None]})[0][0]
    return v / (np.linalg.norm(v) + 1e-9)


def ressemblance(son):
    """De -1 à 1 : à quel point ce son ressemble à ta voix. None : pas d'empreinte ou pas de voix."""
    if not disponible() or not empreinte_enregistree():
        return None, 0.0
    _charger()
    voix = seulement_la_voix(np.asarray(son, dtype=np.float32).reshape(-1))
    v = vecteur(voix, deja_nettoye=True)
    if v is None:
        return None, len(voix) / FREQUENCE
    score, duree = float(np.dot(v, _empreinte)), len(voix) / FREQUENCE
    if score >= SEUIL_AFFINER and duree >= 2.0:
        _affiner(v)
    return score, duree


def _affiner(v):
    """C'est clairement toi : l'empreinte se rapproche un tout petit peu de ta voix d'aujourd'hui
    (son micro, sa pièce, sa voix du matin). Elle ne bouge que de 3 % à chaque fois."""
    global _empreinte
    with _verrou:
        nouvelle = 0.97 * _empreinte + 0.03 * v
        nouvelle /= np.linalg.norm(nouvelle) + 1e-9
        _empreinte = nouvelle.astype(np.float32)
    try:
        np.save(FICHIER_EMPREINTE, _empreinte)
    except Exception:
        pass


def est_toi(son):
    """True si c'est sa voix, False si c'est quelqu'un d'autre, None si on ne peut pas savoir
    (pas encore d'empreinte, ou trop peu de voix pour juger : dans le doute, on écoute)."""
    score, duree = ressemblance(son)
    if score is None:
        return None
    return score >= (SEUIL_COURT if duree < 1.2 else SEUIL)


def enregistrer_empreinte(sons):
    """sons : quelques phrases que tu as lues. Renvoie le nombre de phrases utilisables."""
    global _empreinte
    vecteurs = [v for v in (vecteur(s) for s in sons) if v is not None]
    if not vecteurs:
        return 0
    moyenne = np.mean(vecteurs, axis=0)
    moyenne /= np.linalg.norm(moyenne) + 1e-9
    np.save(FICHIER_EMPREINTE, moyenne.astype(np.float32))
    with _verrou:
        _empreinte = moyenne.astype(np.float32)
    return len(vecteurs)


def oublier_empreinte():
    """Sans empreinte, Jarvis écoute toutes les voix, comme avant. (Le fichier est renommé, pas supprimé.)"""
    global _empreinte
    if FICHIER_EMPREINTE.exists():
        FICHIER_EMPREINTE.rename(FICHIER_EMPREINTE.with_suffix(".ancienne.npy"))
    with _verrou:
        _empreinte = None
