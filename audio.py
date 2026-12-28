"""Le son de Jarvis avec l'annulation d'écho du Mac (la même que FaceTime).

Jarvis joue sa voix ici, et le micro passe aussi par ici : macOS retire du micro tout ce qui sort des
haut-parleurs. Il ne reste que ta voix, donc tu peux couper Jarvis juste en parlant.

Le moteur ne tourne que quand Jarvis parle ou t'écoute ; il s'arrête tout seul après 15 s de calme.
Rien de ce que le micro entend n'est enregistré sur le disque.
"""

import ctypes
import queue
import threading
import time

import numpy as np

FREQUENCE_MICRO = 16000   # ce que Whisper et la détection de voix attendent
FREQUENCE_VOIX = 24000    # la voix de Jarvis


def _canal(tampon, n, i=0):
    """Les échantillons d'un AVAudioPCMBuffer, sans copie (PyObjC ne voit pas bien le tableau de pointeurs)."""
    pointeurs = tampon.floatChannelData()[0]
    adresse = int(np.frombuffer(pointeurs.as_buffer(2 * (i + 1)), np.uint64)[i])
    return np.ctypeslib.as_array((ctypes.c_float * n).from_address(adresse))


class Audio:
    def __init__(self):
        self.verrou = threading.RLock()
        self.moteur = None
        self.abonnes = []
        self.fin_prevue = 0.0
        self.derniere_utilisation = 0.0
        self.panne = None  # si l'annulation d'écho ne marche pas sur ce Mac, on garde l'ancienne méthode
        threading.Thread(target=self._surveiller, daemon=True).start()

    # --- Démarrage ------------------------------------------------------------------------------
    def disponible(self):
        try:
            self.assurer()
            return True
        except Exception as e:
            if self.panne is None:
                print(f"(annulation d'écho indisponible : {e})")
            self.panne = str(e)
            return False

    def assurer(self):
        with self.verrou:
            self.derniere_utilisation = time.time()
            if self.moteur is not None:
                return
            if self.panne:
                raise RuntimeError(self.panne)
            import AVFoundation as AV
            moteur = AV.AVAudioEngine.alloc().init()
            moteur.outputNode()
            moteur.mainMixerNode()  # à créer AVANT d'activer l'annulation d'écho, sinon le moteur refuse
            entree = moteur.inputNode()
            ok, erreur = entree.setVoiceProcessingEnabled_error_(True, None)
            if not ok:
                raise RuntimeError(f"annulation d'écho refusée ({erreur})")
            try:  # ne pas baisser le son des autres apps (ta musique) plus que nécessaire
                entree.setVoiceProcessingOtherAudioDuckingConfiguration_((False, 10))
            except Exception:
                pass
            format_micro = entree.outputFormatForBus_(0)
            self.frequence_entree = format_micro.sampleRate()
            self.reste_micro = np.zeros(0, np.float32)  # AVANT d'ouvrir le micro : le premier son arrive parfois tout de suite
            entree.installTapOnBus_bufferSize_format_block_(0, 1024, format_micro, self._micro)
            self.joueur = AV.AVAudioPlayerNode.alloc().init()
            moteur.attachNode_(self.joueur)
            self.format_voix = AV.AVAudioFormat.alloc().initStandardFormatWithSampleRate_channels_(FREQUENCE_VOIX, 1)
            moteur.connect_to_format_(self.joueur, moteur.mainMixerNode(), self.format_voix)
            moteur.prepare()
            ok, erreur = moteur.startAndReturnError_(None)
            if not ok:
                raise RuntimeError(f"le moteur audio ne démarre pas ({erreur})")
            self.joueur.play()
            self.moteur = moteur
            self.fin_prevue = 0.0

    def _surveiller(self):
        while True:
            time.sleep(2)
            with self.verrou:
                if (self.moteur is not None and not self.abonnes and time.time() > self.fin_prevue + 1
                        and time.time() - self.derniere_utilisation > 15):
                    self.arreter()

    def arreter(self):
        with self.verrou:
            if self.moteur is None:
                return
            try:
                self.moteur.inputNode().removeTapOnBus_(0)
                self.joueur.stop()
                self.moteur.stop()
            except Exception:
                pass
            self.moteur = None

    # --- Micro (sans la voix de Jarvis) ---------------------------------------------------------------
    def _micro(self, tampon, quand):
        try:  # une erreur ici ferait « quitter Python de manière imprévue » : on perd juste ce petit bout de son
            self._recevoir_micro(tampon)
        except Exception as e:
            if not getattr(self, "erreur_micro", None):
                self.erreur_micro = f"{type(e).__name__} : {e}"
                print(f"(micro : {self.erreur_micro})", flush=True)

    def _recevoir_micro(self, tampon):
        n = tampon.frameLength()
        son = _canal(tampon, n, 0).copy()
        # 48 kHz → 16 kHz : moyenne de 3 échantillons (suffisant pour la voix)
        facteur = int(round(self.frequence_entree / FREQUENCE_MICRO)) or 1
        son = np.concatenate([self.reste_micro, son])
        utile = len(son) // facteur * facteur
        self.reste_micro = son[utile:]
        son = son[:utile].reshape(-1, facteur).mean(axis=1).astype(np.float32)
        for file in list(self.abonnes):
            file.put(son)

    def ecouter(self):
        """Renvoie une file qui reçoit le son du micro (16 kHz, sans la voix de Jarvis). Penser à arreter_ecoute."""
        self.assurer()
        file = queue.Queue()
        with self.verrou:
            self.abonnes.append(file)
        return file

    def arreter_ecoute(self, file):
        with self.verrou:
            if file in self.abonnes:
                self.abonnes.remove(file)
            self.derniere_utilisation = time.time()

    @staticmethod
    def blocs(file, taille):
        """Découpe le son reçu en blocs de taille fixe."""
        reserve = np.zeros(0, np.float32)
        while True:
            while len(reserve) < taille:
                reserve = np.concatenate([reserve, file.get()])
            yield reserve[:taille]
            reserve = reserve[taille:]

    # --- Haut-parleur -------------------------------------------------------------------------------------
    def jouer(self, son_int16):
        """Met un morceau de voix (int16, 24 kHz) dans la file de lecture. Ne bloque pas."""
        import AVFoundation as AV
        self.assurer()
        n = len(son_int16)
        if not n:
            return
        tampon = AV.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(self.format_voix, n)
        tampon.setFrameLength_(n)
        _canal(tampon, n)[:] = son_int16.astype(np.float32) / 32768.0
        self.joueur.scheduleBuffer_atTime_options_completionHandler_(tampon, None, 0, None)
        maintenant = time.time()
        self.fin_prevue = max(self.fin_prevue, maintenant) + n / FREQUENCE_VOIX
        self.derniere_utilisation = maintenant

    def reste_a_jouer(self):
        return max(0.0, self.fin_prevue - time.time())

    def couper(self):
        """Jarvis se tait tout de suite (le son déjà en file est jeté)."""
        with self.verrou:
            if self.moteur is not None:
                self.joueur.stop()
                self.joueur.play()
            self.fin_prevue = 0.0


AUDIO = Audio()
