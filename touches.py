"""La touche F5 (celle du micro sur le clavier du Mac) : elle fait taire Jarvis, et c'est tout.

Jarvis « attrape » la touche avant le Mac : elle ne lance plus la dictée et ne fait rien d'autre.
Il faut l'autorisation Accessibilité (déjà donnée à Jarvis pour le pilotage de l'écran).
"""

import threading

# 96 : F5 (avec fn, ou si les touches F1-F12 sont réglées en touches de fonction) ;
# 176 : la touche « Dictée » (le micro) des claviers Apple récents.
TOUCHES_STOP = {96, 176}


def surveiller(quand_appuye):
    """Lance la surveillance dans un fil à part. quand_appuye() est appelé à chaque appui sur F5."""
    fil = threading.Thread(target=_boucle, args=(quand_appuye,), daemon=True)
    fil.start()
    return fil


def _boucle(quand_appuye):
    import Quartz
    etat = {"tap": None, "vue": False}

    def rappel(proxy, genre, evenement, refcon):
        if genre in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            Quartz.CGEventTapEnable(etat["tap"], True)  # le Mac l'a mise en pause : on la relance
            return evenement
        if genre == 14:  # touches spéciales (son, luminosité…) : on note seulement leur numéro, une fois
            try:
                import AppKit
                e = AppKit.NSEvent.eventWithCGEvent_(evenement)
                if e.subtype() == 8:
                    numero = (e.data1() & 0xFFFF0000) >> 16
                    if numero not in etat.setdefault("speciales", set()):
                        etat["speciales"].add(numero)
                        print(f"(touche spéciale n° {numero})", flush=True)
            except Exception:
                pass
            return evenement
        if genre not in (Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp):
            return evenement
        code = Quartz.CGEventGetIntegerValueField(evenement, Quartz.kCGKeyboardEventKeycode)
        if code not in TOUCHES_STOP:
            return evenement
        if genre == Quartz.kCGEventKeyDown and not Quartz.CGEventGetIntegerValueField(
                evenement, Quartz.kCGKeyboardEventAutorepeat):
            if not etat["vue"]:
                etat["vue"] = True
                print(f"(touche F5 reconnue, code {code})", flush=True)
            threading.Thread(target=quand_appuye, daemon=True).start()
        return None  # la touche est gardée par Jarvis : la dictée ne se lance pas

    masque = (Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp)
              | Quartz.CGEventMaskBit(14))
    import time
    deja_dit = False
    while True:  # sans l'autorisation Accessibilité, on réessaie : dès qu'elle est donnée, F5 se met à marcher
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionDefault, masque, rappel, None)
        if tap is not None:
            break
        if not deja_dit:
            print("(touche F5 indisponible : il faut l'autorisation Accessibilité pour Jarvis ; je réessaie toutes les 10 s)",
                  flush=True)
            deja_dit = True
        time.sleep(10)
    if deja_dit:
        print("(Accessibilité reçue : la touche F5 marche)", flush=True)
    etat["tap"] = tap
    source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
    Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), source, Quartz.kCFRunLoopCommonModes)
    Quartz.CGEventTapEnable(tap, True)
    Quartz.CFRunLoopRun()
