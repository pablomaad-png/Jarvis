"""Clap clap ! Deux claps des mains ferment la page sur laquelle tu es (l'onglet ou la fenêtre de devant).

Tout se passe sur le Mac : le son du micro est analysé au passage, jamais enregistré.
Un clap = un bruit très bref, fort, aigu et sec. Pour ne pas fermer une page par erreur, Jarvis ignore :
les bruits sourds (porte, table), la parole, les applaudissements (plus de deux claps), et tout ce qui
arrive pendant que tu tapes au clavier ou que tu cliques.
Réglages dans config.ini : clap = double | simple | non, et clap_force (plus petit = plus sensible).
"""

import threading
import time

import numpy as np

FREQUENCE = 16000
TRAME = 160          # 10 ms
ANALYSE = 1280       # on analyse toutes les 80 ms
MEMOIRE = 240        # les 2,4 dernières secondes, en trames


class DetecteurClap:
    def __init__(self, quand_clap, mode="double", force=0.05, au_clavier=None):
        self.quand_clap, self.mode, self.force = quand_clap, mode, force
        self.au_clavier = au_clavier or (lambda: False)
        self.verrou = threading.Lock()
        self.repos_jusqua = 0
        self.oublier()

    def oublier(self):
        """Le micro vient de se rouvrir : on repart de zéro."""
        self.son, self.attente = np.zeros(0, np.float32), np.zeros(0, np.float32)
        self.position = 0  # numéro de la première trame gardée

    def ecouter(self, bloc):
        """bloc : un morceau de son du micro (nombres entre -1 et 1, 16 kHz)."""
        if self.mode == "non" or not self.verrou.acquire(blocking=False):
            return False
        try:
            self.attente = np.concatenate([self.attente, np.asarray(bloc, np.float32).reshape(-1)])
            if len(self.attente) < ANALYSE:
                return False
            n = len(self.attente) // TRAME * TRAME
            self.son = np.concatenate([self.son, self.attente[:n]])
            self.attente = self.attente[n:]
            trop = len(self.son) // TRAME - MEMOIRE
            if trop > 0:
                self.son = self.son[trop * TRAME:]
                self.position += trop
            if not self._reconnu():
                return False
        finally:
            self.verrou.release()
        if self.au_clavier():
            return False
        threading.Thread(target=self.quand_clap, daemon=True).start()
        return True

    def _claps(self, r):
        """Les trames où commence un clap."""
        trouves, fond = [], float(np.percentile(r, 30)) + 1e-5
        for i in np.flatnonzero(r >= max(self.force, 6 * fond)):
            if i < 6 or i + 18 > len(r) or r[i] < r[max(0, i - 3):i + 8].max():
                continue
            if r[i - 6:i - 2].max() > 0.3 * r[i]:            # un clap démarre d'un coup
                continue
            if r[i + 10:i + 18].mean() > 0.22 * r[i]:         # … et s'éteint aussitôt (pas la voix)
                continue
            morceau = self.son[(i - 1) * TRAME:(i + 3) * TRAME]
            spectre = np.abs(np.fft.rfft(morceau * np.hanning(len(morceau)))) ** 2
            f = np.fft.rfftfreq(len(morceau), 1 / FREQUENCE)
            if spectre[f > 1200].sum() < 0.4 * spectre[f > 80].sum():  # un bruit sourd : porte, table
                continue
            trouves.append(int(i))
        return trouves

    def _reconnu(self):
        r = np.sqrt((self.son.reshape(-1, TRAME) ** 2).mean(axis=1))
        if len(r) < 70 or r[-60:].max() < self.force:
            return False
        claps = [c for c in self._claps(r) if c + self.position >= self.repos_jusqua]
        voulu = 2 if self.mode == "double" else 1
        if len(claps) != voulu:
            return False
        a, b = claps[0], claps[-1]
        if len(r) - b < 42:  # on attend 0,4 s de calme : plus de claps = des applaudissements
            return False
        if voulu == 2 and not (12 <= b - a <= 75 and max(r[a], r[b]) < 4 * min(r[a], r[b])):
            return False
        calme = 0.35 * min(r[a], r[b])
        autour = [r[max(0, a - 40):max(0, a - 3)], r[b + 14:b + 42]]
        if voulu == 2:
            autour.append(r[a + 14:max(a + 14, b - 3)])
        if any(len(z) and z.max() > calme for z in autour):
            return False
        self.repos_jusqua = self.position + b + 100
        return True


def au_clavier():
    """True si tu viens de taper ou de cliquer (le bruit d'une touche ne doit jamais fermer une page)."""
    try:
        import Quartz
        etat = Quartz.kCGEventSourceStateCombinedSessionState
        return min(Quartz.CGEventSourceSecondsSinceLastEventType(etat, genre) for genre in
                   (Quartz.kCGEventKeyDown, Quartz.kCGEventLeftMouseDown)) < 1.6
    except Exception:
        return False
