/* Lanceur de Jarvis.app : exécute le script Resources/lanceur.sh.
   Compilation : clang -O2 -o Jarvis.app/Contents/MacOS/Jarvis sources/lanceur.c */
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <unistd.h>
int main(void) {
    char chemin[PATH_MAX], script[PATH_MAX];
    uint32_t taille = sizeof(chemin);
    if (_NSGetExecutablePath(chemin, &taille) != 0) return 1;
    snprintf(script, sizeof(script), "%s/../Resources/lanceur.sh", dirname(chemin));
    execl("/bin/bash", "bash", script, (char *)NULL);
    return 1;
}
