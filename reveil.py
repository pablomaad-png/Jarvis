"""Le mot de réveil « Hey Jarvis », entièrement sur le Mac (rien ne part sur internet).

Deux étages, pour être à la fois fiable et économe :
1. openWakeWord écoute en permanence (environ 1 ms de calcul toutes les 80 ms).
   Il a été entraîné sur l'accent anglais : avec un accent français, son score reste bas.
   On accepte donc le moindre signe de « Hey Jarvis » (seuil_candidat)…
2. … et Whisper confirme en écoutant la phrase : il faut qu'il entende vraiment « Jarvis ».
   Si tu enchaînes (« Hey Jarvis, quelle heure est-il ? »), la question est gardée.
"""

import collections
import queue
import re
import unicodedata

import numpy as np

FREQUENCE = 16000
TRANCHE = 1280  # 80 ms : la taille attendue par openWakeWord

# Ce que Whisper écrit quand on dit « Jarvis » avec différents accents.
JARVIS = re.compile(r"\b(dj|j|ch|g)\s?[ae]r\s?v[iy]\w*")
AVANT_JARVIS = re.compile(r"^.*?\b(dj|j|ch|g)\s?[ae]r\s?v[iy]\w*[\s,.!?]*", re.S | re.I)


def _simplifier(texte):
    texte = unicodedata.normalize("NFD", texte.lower())
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z' ]", " ", texte)).strip()


def contient_jarvis(texte):
    """Renvoie (oui ou non, la suite de la phrase après « Jarvis »)."""
    if not JARVIS.search(_simplifier(texte)):
        return False, ""
    reste = AVANT_JARVIS.sub("", texte.strip(), count=1).strip(" ,.!?")
    return True, reste


class Reveil:
    def __init__(self, oreille, transcrire, seuil_direct=0.3, seuil_candidat=0.03, silence_fin=0.8):
        from openwakeword.model import Model
        import openwakeword.utils
        openwakeword.utils.download_models(["hey_jarvis"])  # ne télécharge que la première fois
        self.modele = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        self.oreille = oreille
        self.transcrire = transcrire
        self.verifier = None   # fonction appelée souvent : renvoie un clic en attente, ou None
        self.verifier_voix = None  # fonction(son) : False si ce n'est pas ta voix
        self.quand_son = None  # le détecteur de claps (clap.py) : il écoute le même micro
        self.par_clic = False
        self.seuil_direct = seuil_direct
        self.seuil_candidat = seuil_candidat
        self.silence_fin = silence_fin
        self.faux_reveils = 0

    def _micro(self):
        """Donne le son du micro par tranches de 80 ms."""
        import sounddevice as sd
        tranches = queue.Queue()
        flux = sd.InputStream(samplerate=FREQUENCE, channels=1, dtype="int16", blocksize=TRANCHE,
                              callback=lambda donnees, *_: tranches.put(donnees[:, 0].copy()))
        if self.quand_son is not None:
            self.quand_son.oublier()
        with flux:
            while True:
                tranche = tranches.get()
                if self.quand_son is not None:
                    self.quand_son.ecouter(tranche.astype(np.float32) / 32768.0)
                yield tranche

    def attendre(self, source=None):
        """Attend « Hey Jarvis ». Renvoie la suite de la phrase (« » si tu n'as rien ajouté).

        source : pour les tests, un itérateur de tranches de son ; sinon le micro.
        """
        source = source if source is not None else self._micro()
        self.modele.reset()
        self.par_clic = False
        recent = collections.deque(maxlen=int(2.0 * FREQUENCE / TRANCHE))  # les 2 dernières secondes
        for tranche in source:
            clic = self.verifier() if self.verifier else None
            if clic is not None:  # un clic sur l'orbe ("") ou sur une carte (sa réponse)
                self.par_clic = bool(clic)
                return clic
            recent.append(tranche)
            score = self.modele.predict(tranche)["hey_jarvis"]
            if score < self.seuil_candidat:
                continue

            # Peut-être « Hey Jarvis ». Vérification rapide d'abord : 0,6 s de plus, et Whisper écoute
            # seulement ces 2,6 secondes. Une fausse alerte (télé, musique, discussion) est écartée en
            # une seconde environ, au lieu d'écouter jusqu'à 8 secondes et de tout transcrire.
            morceaux = list(recent)
            niveaux = [self._niveau(t) for t in morceaux]
            seuil = max(0.012, float(np.percentile(niveaux, 20)) * 3)
            if score < self.seuil_direct:
                for suite in source:
                    morceaux.append(suite)
                    if len(morceaux) >= len(recent) + int(0.6 * FREQUENCE / TRANCHE):
                        break
                debut = np.concatenate(morceaux).astype(np.float32) / 32768.0
                if not contient_jarvis(self.transcrire(self.oreille, debut, indice="Hey Jarvis,"))[0]:
                    self.faux_reveils += 1
                    # on n'écrit jamais ce qui a été entendu autour de toi : seulement le score
                    print(f"(fausse alerte ignorée, score {score:.2f})")
                    self.modele.reset()
                    recent.clear()
                    continue
            # C'est bien « Jarvis » : on écoute jusqu'à la fin de la phrase (20 s au maximum).
            silence = 0.0
            for suite in source:
                morceaux.append(suite)
                silence = 0.0 if self._niveau(suite) > seuil else silence + TRANCHE / FREQUENCE
                if silence >= self.silence_fin or len(morceaux) * TRANCHE > 20 * FREQUENCE:
                    break
            son = np.concatenate(morceaux).astype(np.float32) / 32768.0
            texte = self.transcrire(self.oreille, son, indice="Hey Jarvis,")
            reveille, reste = contient_jarvis(texte)
            if self.verifier_voix is not None and not self.verifier_voix(son):
                reveille, score = False, 0.0
            if reveille or score >= self.seuil_direct:
                return reste if reveille else ""
            self.faux_reveils += 1
            print("(fausse alerte ignorée)")  # on n'écrit jamais ce qui a été entendu autour de toi
            self.modele.reset()
            recent.clear()
        return None

    @staticmethod
    def _niveau(tranche):
        son = tranche.astype(np.float32) / 32768.0
        return float(np.sqrt(np.mean(son ** 2)))
