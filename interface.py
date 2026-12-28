"""La fenêtre de l'orbe 3D de Jarvis : transparente, au-dessus de tout.

Les clics passent à travers, sauf sur les cartes et sur l'orbe : là, tu peux cliquer (réponse de quiz,
bouton, rappel à cocher, croix pour fermer). Chaque clic utile est écrit sur la sortie, en une ligne
« CLIC {…} », pour jarvis.py.

Elle est lancée par jarvis.py, qui lui envoie des messages (une ligne JSON par message) :
  {"etat": "ecoute" | "reflexion" | "parle" | "veille"}
  {"niveau": 0.0 à 1.0}             le volume du son (ta voix ou celle de Jarvis)
  {"texte": "...", "qui": "toi" | "jarvis"}
En veille, la fenêtre disparaît et ne calcule plus rien.
Pour la voir seule :  python3 interface.py --demo
"""

import json
import sys
import threading
import time
from pathlib import Path

import AppKit
import Foundation
import objc
import WebKit
from PyObjCTools import AppHelper

DOSSIER = Path(__file__).resolve().parent
PLACE_ORBE = DOSSIER / ".place_orbe.json"  # où tu as posé l'orbe


class Messager(AppKit.NSObject, protocols=[objc.protocolNamed("WKScriptMessageHandler")]):
    """Reçoit les messages de la page (où sont les cartes, sur quoi tu as cliqué)."""

    def userContentController_didReceiveScriptMessage_(self, controleur, message):
        try:
            donnees = json.loads(str(message.body()))
        except Exception:
            return
        if isinstance(donnees, dict):
            self.orbe.recevoir_de_la_page(donnees)


class Orbe(AppKit.NSObject):
    def applicationDidFinishLaunching_(self, _):
        # Tout l'écran (sans la barre des menus) : Jarvis peut poser ses cartes où il veut.
        ecran = AppKit.NSScreen.mainScreen().visibleFrame()
        x, y = ecran.origin.x, ecran.origin.y
        LARGEUR, HAUTEUR = ecran.size.width, ecran.size.height
        # Un « panneau » qui ne prend jamais la main : cliquer une carte ne fait pas quitter ton app.
        fenetre = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((x, y), (LARGEUR, HAUTEUR)),
            AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel,
            AppKit.NSBackingStoreBuffered, False)
        fenetre.setHidesOnDeactivate_(False)
        fenetre.setBecomesKeyOnlyIfNeeded_(True)
        fenetre.setOpaque_(False)
        fenetre.setBackgroundColor_(AppKit.NSColor.clearColor())
        fenetre.setHasShadow_(False)
        fenetre.setSharingType_(AppKit.NSWindowSharingNone)  # invisible sur les captures : Jarvis voit ton écran sans l'orbe
        fenetre.setLevel_(AppKit.NSStatusWindowLevel)      # au-dessus des autres fenêtres
        fenetre.setIgnoresMouseEvents_(True)                # les clics passent à travers
        fenetre.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces      # sur tous les bureaux
            | AppKit.NSWindowCollectionBehaviorStationary
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary  # même par-dessus une app en plein écran
            | AppKit.NSWindowCollectionBehaviorIgnoresCycle)

        configuration = WebKit.WKWebViewConfiguration.alloc().init()
        self.messager = Messager.alloc().init()
        self.messager.orbe = self
        configuration.userContentController().addScriptMessageHandler_name_(self.messager, "jarvis")
        vue = WebKit.WKWebView.alloc().initWithFrame_configuration_(((0, 0), (LARGEUR, HAUTEUR)), configuration)
        vue.setValue_forKey_(False, "drawsBackground")       # fond transparent
        vue.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)  # suit la taille de la fenêtre
        page = Foundation.NSURL.fileURLWithPath_(str(DOSSIER / "interface" / "orbe.html"))
        vue.loadFileURL_allowingReadAccessToURL_(page, page.URLByDeletingLastPathComponent())
        fenetre.setContentView_(vue)
        vue.setNavigationDelegate_(self)

        self.fenetre, self.vue = fenetre, vue
        self.plein, self.jeton_plein = False, 0
        self.visible, self.jeton = False, 0
        self.prete, self.en_attente = False, []
        self.tableau = False  # une carte est-elle affichée ?
        self.garder_jusqua = 0.0  # un compte à rebours garde la fenêtre affichée jusqu'à cette heure
        self.zones, self.interactives = [], 0  # où sont les cartes (pour savoir où les clics s'arrêtent)
        self.survol, self.appui_dedans, self.appuye = False, False, False
        self.derniere_position, self.derniere_activite, self.derniere_carte = None, 0.0, 0.0
        self.cartes_permanentes, self.etat_courant = False, "veille"  # les cartes restent jusqu'à ce que tu les fermes
        self.glisse, self.minuterie_glisse = False, None  # tu déplaces l'orbe à la souris
        threading.Thread(target=lire_messages, args=(self,), daemon=True).start()
        # 25 fois par seconde : la souris est-elle sur une carte ? (aucune autorisation nécessaire)
        Foundation.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.04, self, "surveiller:", None, True)

    def surveiller_(self, _):
        fenetre = self.fenetre
        if self.glisse:
            return  # suivre: s'en occupe, 60 fois par seconde
        if not self.visible or not self.zones:
            if not fenetre.ignoresMouseEvents():
                fenetre.setIgnoresMouseEvents_(True)
            if self.survol:
                self.survol = False
                self.envoyer_a_la_page({"souris": None})
            return
        souris, cadre = AppKit.NSEvent.mouseLocation(), fenetre.frame()
        x = souris.x - cadre.origin.x
        y = cadre.size.height - (souris.y - cadre.origin.y)
        dedans = any(zx <= x <= zx + zl and zy <= y <= zy + zh for zx, zy, zl, zh in self.zones)
        if dedans == fenetre.ignoresMouseEvents():
            fenetre.setIgnoresMouseEvents_(not dedans)  # sur une carte : la fenêtre attrape le clic
        appuye = bool(AppKit.NSEvent.pressedMouseButtons() & 1)
        if appuye and not self.appuye:
            self.appui_dedans = dedans
            if dedans:  # la page dira si c'est un clic, ou l'orbe que tu fais glisser
                self.glisse = True
                self.envoyer_a_la_page({"appui": [x, y]})
                self.minuterie_glisse = Foundation.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                    1 / 60, self, "suivre:", None, True)
                self.survol, self.appuye = True, True
                return
        if dedans:
            self.derniere_activite = time.time()
            if (round(x), round(y)) != self.derniere_position:
                self.derniere_position = (round(x), round(y))
                self.envoyer_a_la_page({"souris": [x, y]})
        elif self.survol:
            self.derniere_position = None
            self.envoyer_a_la_page({"souris": None})
        self.survol, self.appuye = dedans, appuye

    def suivre_(self, _):
        """Le bouton de la souris est enfoncé sur l'orbe ou une carte : on suit le mouvement jusqu'au relâchement."""
        souris, cadre = AppKit.NSEvent.mouseLocation(), self.fenetre.frame()
        position = [souris.x - cadre.origin.x, cadre.size.height - (souris.y - cadre.origin.y)]
        self.derniere_activite = time.time()
        if AppKit.NSEvent.pressedMouseButtons() & 1:
            if position != self.derniere_position:
                self.derniere_position = position
                self.envoyer_a_la_page({"glisser": position})
            return
        self.minuterie_glisse.invalidate()
        self.minuterie_glisse, self.glisse, self.appuye = None, False, False
        self.envoyer_a_la_page({"lacher": position})

    @objc.python_method
    def recevoir_de_la_page(self, donnees):
        if "zones" in donnees:
            self.zones = [z for z in donnees["zones"] if isinstance(z, list) and len(z) == 4]
            avant, self.tableau = self.tableau, bool(donnees.get("cartes"))
            if avant and not self.tableau and self.cartes_permanentes and self.etat_courant == "veille":
                self.jeton += 1  # la dernière carte vient d'être fermée : la fenêtre peut s'en aller
                AppHelper.callLater(1.2, self.cacher, self.jeton)
            self.interactives = int(donnees.get("interactives") or 0)
        if donnees.get("bilan_fini") and self.plein:  # l'écran du récap s'est refermé (question, veille, minuterie)
            self.jeton_plein += 1
            AppHelper.callLater(1.4, self.plein_ecran, False, self.jeton_plein)
        if "orbe_place" in donnees:  # l'orbe a changé de place : on s'en souvient pour la prochaine fois
            try:
                PLACE_ORBE.write_text(json.dumps(donnees["orbe_place"]))
            except OSError:
                pass
        if donnees.get("clic"):
            self.derniere_activite = time.time()
            print("CLIC " + json.dumps(donnees, ensure_ascii=False), flush=True)

    def webView_didFinishNavigation_(self, vue, navigation):
        """La page de l'orbe est chargée : on lui envoie les messages arrivés entre-temps."""
        self.prete = True
        try:
            self.envoyer_a_la_page({"place_orbe": json.loads(PLACE_ORBE.read_text())})
        except (OSError, ValueError):
            pass
        for message in self.en_attente:
            self.envoyer_a_la_page(message)
        self.en_attente = []

    @objc.python_method
    def envoyer_a_la_page(self, message):
        script = "window.jarvis && jarvis.recevoir(%s)" % json.dumps(message, ensure_ascii=False)
        self.vue.evaluateJavaScript_completionHandler_(script, None)

    @objc.python_method
    def plein_ecran(self, actif, jeton=None):
        """Pendant le récap : la fenêtre couvre TOUT l'écran, barre des menus et Dock compris."""
        if jeton is not None and jeton != self.jeton_plein:
            return
        ecran = AppKit.NSScreen.mainScreen()
        cadre = ecran.frame() if actif else ecran.visibleFrame()
        self.fenetre.setLevel_(AppKit.NSScreenSaverWindowLevel if actif else AppKit.NSStatusWindowLevel)
        self.fenetre.setFrame_display_(cadre, True)
        self.plein = actif

    @objc.python_method
    def appliquer(self, message):
        etat = message.get("etat")
        if etat:
            self.etat_courant = etat
        if "cartes_permanentes" in message:
            self.cartes_permanentes = bool(message["cartes_permanentes"])
        if "bilan" in message:
            self.jeton_plein += 1
            if message["bilan"]:
                self.plein_ecran(True)
            elif self.plein:  # le voile s'efface d'abord en douceur, puis la fenêtre reprend sa taille
                AppHelper.callLater(1.4, self.plein_ecran, False, self.jeton_plein)
        if message.get("effacer") == "tout":
            self.tableau = False
        if "tableau" in message:
            self.tableau = bool(message["tableau"])
            self.derniere_carte = time.time()
            for bloc in (message["tableau"] or {}).get("blocs", []) if isinstance(message["tableau"], dict) else []:
                if isinstance(bloc, dict) and isinstance(bloc.get("minuteur"), dict):
                    # Un compte à rebours reste affiché jusqu'au bout, même quand Jarvis se met en veille.
                    minutes = float(bloc["minuteur"].get("minutes") or 0)
                    self.garder_jusqua = time.time() + minutes * 60 + 8
            if self.tableau and not self.visible:
                self.fenetre.orderFrontRegardless()
                self.visible = True
        if etat and etat != "veille":
            self.jeton += 1
            if not self.visible:
                self.fenetre.orderFrontRegardless()
                self.visible = True
        elif etat == "veille":
            self.jeton += 1
            jeton = self.jeton
            # Le temps que l'orbe s'efface en douceur ; un tableau reste 45 secondes, pour finir de le lire.
            AppHelper.callLater(45 if self.tableau else 1.2, self.cacher, jeton)
        if self.prete:
            self.envoyer_a_la_page(message)
        elif "niveau" not in message:  # inutile de garder les niveaux sonores passés
            self.en_attente.append(message)

    @objc.python_method
    def cacher(self, jeton):
        reste = self.garder_jusqua - time.time()
        if jeton == self.jeton and reste > 0:
            AppHelper.callLater(min(reste, 60), self.cacher, jeton)
            return
        # Tu as la souris sur une carte, ou un quiz attend ta réponse : on garde l'affichage.
        occupe = (time.time() - self.derniere_activite < 30
                  or (self.interactives and time.time() - self.derniere_carte < 180))
        if jeton == self.jeton and self.tableau and occupe:
            AppHelper.callLater(10, self.cacher, jeton)
            return
        if jeton == self.jeton and self.tableau and self.cartes_permanentes:
            return  # les cartes restent : la fenêtre partira quand tu auras fermé la dernière
        if jeton == self.jeton and self.tableau:
            self.tableau = False
            self.envoyer_a_la_page({"tableau": None})
            AppHelper.callLater(0.8, self.cacher, jeton)
            return
        if jeton == self.jeton and self.visible:
            self.fenetre.orderOut_(None)
            self.visible = False
            if self.plein:
                self.plein_ecran(False)


def lire_messages(orbe):
    for ligne in sys.stdin:
        try:
            message = json.loads(ligne)
        except ValueError:
            continue
        AppHelper.callAfter(orbe.appliquer, message)
    AppHelper.callAfter(AppKit.NSApp().terminate_, None)  # Jarvis s'est arrêté : on ferme


def demo():
    """Fait défiler les états, pour voir l'orbe sans lancer Jarvis."""
    time.sleep(1.0)
    scenario = [
        ({"etat": "ecoute"}, 0.5), ({"texte": "Interroge-moi sur les fonctions", "qui": "toi"}, 1.5),
        ({"etat": "reflexion"}, 1.5), ({"etat": "parle"}, 0.1), ({"humeur": "joie"}, 0.1), ({"regarde": True}, 0.1),
        ({"tableau": {"position": "droite", "titre": "Question 3 sur 5", "blocs": [{"qcm": {
            "question": "Combien de solutions a $x^2 - 5x + 6 = 0$ ?", "choix": ["Aucune", "Une seule", "Deux : $2$ et $3$"],
            "score": "Score : 2 / 2"}}]}}, 0.4),
        ({"tableau": {"position": "gauche", "titre": "Ventes Vinted", "blocs": [
            {"chiffre": "412 €", "legende": "décembre"}, {"chiffre": "+18 %", "legende": "vs novembre", "bravo": True},
            {"barres": {"etiquettes": ["sept.", "oct.", "nov.", "déc."], "valeurs": [280, 390, 349, 412], "unite": " €"}}]}}, 0.4),
        ({"tableau": {"position": "bas-droite", "blocs": [{"minuteur": {"minutes": 25, "legende": "Concentration"}}]}}, 0.4),
        ({"tableau": {"position": "haut-gauche", "blocs": [{"liste": [{"texte": "Envoyer le colis Lacoste", "fait": True}, "Réviser les vecteurs"]}]}}, 0.4),
    ]
    for message, pause in scenario:
        print(json.dumps(message), flush=True)
        time.sleep(pause)
    for i in range(80):  # une voix qui monte et descend
        print(json.dumps({"niveau": abs(__import__("math").sin(i / 3)) * 0.8}), flush=True)
        time.sleep(0.05)
    print(json.dumps({"etat": "veille"}), flush=True)
    time.sleep(2)


if __name__ == "__main__":
    if "--demo" in sys.argv:
        import subprocess
        p = subprocess.Popen([sys.executable, __file__], stdin=subprocess.PIPE, text=True)
        sys.stdout = p.stdin
        demo()
        p.stdin.close()
        p.wait()
    else:
        application = AppKit.NSApplication.sharedApplication()
        application.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)  # pas d'icône dans le Dock
        orbe = Orbe.alloc().init()
        application.setDelegate_(orbe)
        AppHelper.runEventLoop()
