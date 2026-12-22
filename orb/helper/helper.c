// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Starts the assistant's program, and stays beside it for as long as it runs.
//
// macOS asks to use the microphone, or to watch for the talk key, in the name
// of whichever app started the program that wants it. Started from here that's
// the assistant's own name; started any other way it's "python3.12" or
// Terminal. So this does one thing: run the folder's own Python on
// assistant.main, pass on a request to stop, and end the way it ended.
//
// What it starts is written in this app's own Info.plist when the app is
// built, and it won't start at all if the app was changed since it was signed.
// It takes no arguments, and asks macOS itself whose account this is and where
// its folders are, whatever the app that started it says, so nothing can be
// slipped into the program through it. The honest limit: the
// program is the Python in the assistant's folder, and anything already
// running on the owner's account can change that.
//
// "helper", beside this file, is this file compiled, because a Mac without
// Apple's developer tools can't compile it. The fingerprint of the source is
// inside it, and a test compares the two. To make it again after a change:
//
//   cc -arch arm64 -mmacosx-version-min=13.0 -Os -Wall -Wextra -Werror
//      -DSOURCE="\"helper.c sha256:$(shasum -a 256 helper.c | cut -c1-64)\""
//      -framework CoreFoundation -framework Security -Wl,-x,-reproducible -o helper helper.c
//
// then put its own sha256 in reviewed-binaries.json.

#include <CoreFoundation/CoreFoundation.h>
#include <Security/Security.h>
#include <pwd.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/param.h>
#include <sys/wait.h>
#include <unistd.h>

__attribute__((used)) static const char source[] = SOURCE;

enum { CHANGED = 78, CANT_START = 71 };       // what it ends with when it never started the program

// Whether this app is still exactly as it was signed, its Info.plist included.
static int unchanged(void) {
    SecCodeRef self = NULL;
    SecStaticCodeRef app = NULL;
    int ok = SecCodeCopySelf(kSecCSDefaultFlags, &self) == errSecSuccess
          && SecCodeCheckValidity(self, kSecCSDefaultFlags, NULL) == errSecSuccess
          && SecCodeCopyStaticCode(self, kSecCSDefaultFlags, &app) == errSecSuccess
          && SecStaticCodeCheckValidity(app, kSecCSStrictValidate, NULL) == errSecSuccess;
    if (app) CFRelease(app);
    if (self) CFRelease(self);
    return ok;
}

// A full path from the Info.plist. 0 if it isn't there or isn't one.
static int written(CFStringRef key, char *out, size_t size) {
    CFTypeRef v = CFBundleGetValueForInfoDictionaryKey(CFBundleGetMainBundle(), key);
    return v && CFGetTypeID(v) == CFStringGetTypeID()
        && CFStringGetFileSystemRepresentation((CFStringRef)v, out, (CFIndex)size) && out[0] == '/';
}

static void nothing(int sig) { (void)sig; }

int main(int argc, char **argv) {
    (void)argv;
    if (argc > 1) {
        fputs("It takes no arguments.\n", stderr);
        return CANT_START;
    }
    if (!unchanged()) {
        fputs("This app was changed after it was signed, so it won't start. Build the orb again.\n", stderr);
        return CHANGED;
    }
    char folder[MAXPATHLEN], home[MAXPATHLEN], python[MAXPATHLEN + 32], home_is[MAXPATHLEN + 32];
    if (!written(CFSTR("AssistantFolder"), folder, sizeof folder)) {
        fputs("This app doesn't say where the assistant is. Build the orb again.\n", stderr);
        return CANT_START;
    }
    snprintf(python, sizeof python, "%s/.venv/bin/python", folder);

    char path[MAXPATHLEN * 2], temp[MAXPATHLEN], *env[16];
    int n = 0;
    const struct passwd *me = getpwuid(getuid());
    if (!me || !me->pw_dir || me->pw_dir[0] != '/') {
        fputs("macOS didn't say whose account this is.\n", stderr);
        return CANT_START;
    }
    const char *const mine[][2] = {{"HOME", me->pw_dir}, {"USER", me->pw_name}, {"LOGNAME", me->pw_name},
                                   {"SHELL", me->pw_shell}, {"LANG", getenv("LANG")},
                                   {"__CF_USER_TEXT_ENCODING", getenv("__CF_USER_TEXT_ENCODING")},
                                   {"TMPDIR", confstr(_CS_DARWIN_USER_TEMP_DIR, temp, sizeof temp) ? temp : NULL}};
    for (size_t i = 0; i < sizeof mine / sizeof *mine; i++) {
        if (mine[i][1] && asprintf(&env[n], "%s=%s", mine[i][0], mine[i][1]) > 0) n++;
    }
    snprintf(path, sizeof path, "PATH=%s/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
             me->pw_dir);
    env[n++] = path;
    if (CFBundleGetValueForInfoDictionaryKey(CFBundleGetMainBundle(), CFSTR("AssistantHome"))) {
        if (!written(CFSTR("AssistantHome"), home, sizeof home)) {      // never the other assistant's by mistake
            fputs("This app doesn't say where the assistant keeps its things. Build the orb again.\n", stderr);
            return CANT_START;
        }
        snprintf(home_is, sizeof home_is, "ASSISTANT_HOME=%s", home);
        env[n++] = home_is;
    }
    env[n] = NULL;

    sigset_t ours, none;
    sigemptyset(&none);
    sigemptyset(&ours);
    const int passed_on[] = {SIGTERM, SIGINT, SIGHUP};
    for (size_t i = 0; i < 3; i++) sigaddset(&ours, passed_on[i]);
    sigaddset(&ours, SIGCHLD);
    signal(SIGCHLD, nothing);                 // or macOS never hands it to sigwait
    sigprocmask(SIG_BLOCK, &ours, NULL);

    posix_spawnattr_t how;
    posix_spawnattr_init(&how);
    posix_spawnattr_setsigmask(&how, &none);
    posix_spawnattr_setsigdefault(&how, &ours);
    posix_spawnattr_setflags(&how, POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF);
    char *words[] = {python, "-m", "assistant.main", NULL};
    pid_t child = 0;
    int bad = chdir(folder) ? -1 : posix_spawn(&child, python, NULL, &how, words, env);
    if (bad) {
        fputs("The assistant's program didn't start. Is it installed, and its folder where it was?\n", stderr);
        return CANT_START;
    }
    for (;;) {
        int sig = 0, status = 0;
        if (sigwait(&ours, &sig)) continue;
        if (sig != SIGCHLD) {
            kill(child, sig);
            continue;
        }
        if (waitpid(child, &status, WNOHANG) != child) continue;
        if (WIFEXITED(status)) return WEXITSTATUS(status);
        if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    }
}
