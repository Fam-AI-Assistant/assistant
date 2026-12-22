# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's steps for the extras, each off until it's asked for here
(setup_steps.py has the rest, and the order).

  premium voice   a voice from the owner's own ElevenLabs account, each of
                  which can be heard first (premium_voice.py)
  weather         which town the weather is for: a name or a postal code,
                  never an address (place_lookup.py)
  what to follow  the teams, the news and the stocks its cards show
  alert email     from the owner's own mail account to itself, on once a test
                  email has gone and they've said it arrived (alerts.py)
  morning recap   whether one comes each morning, when, and how

What's looked up on the internet is tried before anything is saved, so what's
saved works. The town, the teams, the voices and the address are put as
setup_engine.Now: whoever is answering reads them, and the assistant is never
told.
"""
from __future__ import annotations

import re
import time

from assistant import (
    alerts, briefing_status, config, credentials, dash_markets, dash_news, dash_scores, dashboards, downloads, household,
    models, morning_briefing, morning_recap, place_lookup, premium_voice, setup_record, voice_samples, weather_here)
from assistant.setup_engine import (
    HIDDEN, ONE_OF, Asking, DoesntFit, Now, Part, Pick, Question, Session, card, plain_words, yes_no)

NONE = {"none", "no", "nothing", "nope"}
A_KEY = {"fits": lambda typed: typed if re.fullmatch(r"[\x21-\x7e]{10,300}", typed) else None,
         "no": "That doesn't look like a key (no spaces, 10 to 300 letters and digits). Try again, or press Return."}


# ---- for these and setup_steps.py's ----------------------------------------------------------------

def saved(name: str) -> bool:
    try:
        return bool(credentials.get(name))
    except (OSError, ValueError):
        return False


def clock_words(at: str) -> str:
    hour, minute = map(int, at.split(":"))
    return f"{hour % 12 or 12}:{minute:02} {'AM' if hour < 12 else 'PM'}"


def a_time(typed: str) -> str | None:
    """"9:30 pm", "9pm", "21:30" or "07:00", as "21:30". One that could be
    morning or evening, like 9:30, doesn't fit."""
    got = re.fullmatch(r"(\d{1,2})(?::(\d\d))?\s*(?:([ap])\.?m\.?)?", " ".join(typed.lower().split()))
    if not got or not (got.group(2) or got.group(3)):
        return None
    hour, minute, half = int(got.group(1)), int(got.group(2) or 0), got.group(3)
    if not half and 1 <= hour <= 12 and not got.group(1).startswith("0"):
        return None
    if minute > 59 or not (1 <= hour <= 12 if half else hour <= 23):
        return None
    return f"{hour % 12 + (12 if half == 'p' else 0) if half else hour:02}:{minute:02}"


def _found(things, but: tuple[str, ...] = (), plays: bool = False) -> tuple[Pick, ...]:
    """(value, name, what tells it apart) each as a pick, for a list from the
    internet: no two by the same name or by one of `but`, and each by its number too."""
    picks, taken = [], {w.lower() for w in but}
    for n, (value, name, more) in enumerate(things, 1):
        name = name.rstrip(".! ") or "no name"
        word, again = name, 2
        while word.lower() in taken:
            word, again = f"{name} ({again})", again + 1
        taken.add(word.lower())
        picks.append(Pick(value, word, Now(more), (str(n),), plays))
    return tuple(picks)


FROM_THE_LIST = "Type one of the names in the list, or its number."


# ---- premium voice -----------------------------------------------------------------------------------

def premium(s: Session, part: str) -> Asking:
    now = config.load()["elevenlabs"]
    on, there = now["enabled"], saved("elevenlabs")
    if not (yield yes_no("premium voice", "Use a voice from ElevenLabs?", on, title="A premium voice", card=card(
            "Speaks with a voice from ElevenLabs, a company that makes very lifelike ones, instead of the one on this Mac.",
            "Your own ElevenLabs account (daily use takes one of their paid plans) and an API key from it, which you paste "
            "next. Setup also brings ffmpeg, a free program it needs (about 23 MB).",
            "no, until you've lived with the free voice for a while.",
            "Everything it says out loud goes to ElevenLabs to be spoken, what it reads you from your mail or calendar "
            "included, and uses up an allowance you pay for."))):
        if on:
            forget = there and (yield yes_no("premium voice.forget", "Take the ElevenLabs key off this Mac too?", False))
            config.apply(elevenlabs={"enabled": False})
            if forget:
                credentials.forget("elevenlabs")
                setup_record.gone("key", "ElevenLabs key")
            s.say("It's back to the voice on this Mac.")
        return True
    about = ("Make a key at elevenlabs.io, under Developers, API Keys. If it asks what the key may do, it needs Text to "
             "Speech, and Voices (read).",)
    while True:
        typed = yield Question(
            "premium voice.key", "Paste it, or press Return:", HIDDEN, keep="", about=about, **A_KEY,
            keep_says="uses the one that's saved" if there else "leaves this for later")
        if not typed and not there:
            return False
        key = typed or credentials.get("elevenlabs")
        s.say("Asking ElevenLabs which voices you have...")
        try:
            voices = premium_voice.voices(key)
            break
        except premium_voice.NoVoices as e:
            if not typed:
                s.say(f"{e} Nothing is changed.")
                return on
            about = (str(e),)
    try:
        models.bring_ffmpeg(say=s.say)
    except downloads.Failed as e:
        s.say(f"{e}. Nothing is changed.")
        return on
    text = premium_voice.SAMPLE.format(name=household.assistant_name())
    pick, about = "again", ("Which one? They're the ones in your ElevenLabs account, your own first. Listen has it say a "
                            f"few words, which uses about {round(len(text), -1)} letters of your allowance each time.",
                            "For more, add voices to your account at elevenlabs.io, then choose look again.",
                            *((f"There are more than fit: these are the first {premium_voice.MOST}.",)
                              if len(voices) >= premium_voice.MOST else ()))
    while pick == "again":
        names = {v.id: v.name for v in voices}
        if now["voice_id"] and now["voice_id"] not in names:
            names[now["voice_id"]] = now["voice_note"] or "the one you have"
        rows = [(v.id, v.name, v.says) for v in voices]
        rows += [(i, name, "The one you have now.") for i, name in names.items() if i not in {v.id for v in voices}]
        pick = yield Question(
            "premium voice.voice", "Which voice?", ONE_OF, about=about, no=FROM_THE_LIST,
            keep=now["voice_id"] or None, play=lambda which, stopped: premium_voice.play(which, key, text, stopped),
            picks=(*_found(rows, ("look again",), plays=True),
                   Pick("again", "look again", "You've just added one to your account.")))
        if pick == "again":
            s.say("Looking again...")
            try:
                voices = premium_voice.voices(key)
            except premium_voice.NoVoices as e:
                s.say(str(e))
    if typed:
        credentials.put("elevenlabs", typed)
        setup_record.note("key", "ElevenLabs key", "your ElevenLabs API key, in a file of its own")
    config.apply(elevenlabs={"enabled": True, "voice_id": pick, "voice_note": names[pick]})
    s.say("That's its voice from now on. When ElevenLabs can't be reached, the one on this Mac steps in.")
    return True


def premium_now(_: dict) -> str:
    now = config.load()["elevenlabs"]
    return (now["voice_note"] or "on") if now["enabled"] else "off"


# ---- the weather -------------------------------------------------------------------------------------

def weather(s: Session, part: str) -> Asking:
    now = weather_here.home()
    keep = (now["place"] or "where it is now") if now else "none"

    def fits(typed: str) -> str | None:
        typed = " ".join(typed.split())
        if typed != keep and place_lookup.a_street(typed):
            raise DoesntFit("Just the town, or just the postal code, please. It doesn't need your address.")
        return typed if typed.isprintable() and len(typed) <= 60 else None
    place, about = None, (
        "Which town should the weather be for? Its name does, or its postal code, never your address. If there's more than "
        "one of that name, add the state or the country, like Springfield, Illinois.",
        "What you type goes to Open-Meteo, a free weather service, to look up where it is. After that only the middle of "
        "the town goes to them and to the National Weather Service, for the forecast. Type none for no weather.")
    while place is None:
        typed = yield Question("weather", "Town or postal code:", keep=keep, fits=fits, about=about,
                               no="A town's name or a postal code, please, or none.")
        if typed.lower() in NONE:
            if now:
                config.apply(weather={"place": "", "lat": 0.0, "lon": 0.0})
            s.say("No weather, then.")
            return True
        if typed == keep:                     # the place stays; what it's told in may change
            break
        s.say("Looking that up...")
        try:
            found, missed = place_lookup.find(typed)
        except place_lookup.NoAnswer:
            about = ("The place search couldn't be reached. Try again, or press Return to leave it as it is.",)
            continue
        if not found:
            about = (Now(f"No place called \u201c{typed}\u201d was found. Look at how it's spelled, or try the nearest bigger "
                         "town."),)
            continue
        about = (Now(f"None of these seems to be in \u201c{missed}\u201d, but they're the ones by that name."),) if missed else ()
        got = yield Question("weather.which", "Which one is it?", ONE_OF, no=FROM_THE_LIST, about=about, picks=(
            *_found(((str(n), p.called, p.more) for n, p in enumerate(found)), ("none of these",)),
            Pick("none", "none of these", "Type it another way.")))
        place = None if got == "none" else found[int(got)]
        about = ("Try it another way: the state or the country after a comma, its postal code, or a bigger town nearby.",)
    celsius = weather_here.celsius() if place is None or now else place.code not in ("US", "")
    units = yield Question("weather.units", "Fahrenheit or Celsius?", ONE_OF, keep="c" if celsius else "f", picks=(
        Pick("f", "Fahrenheit", also=("f",)), Pick("c", "Celsius", also=("c",))))
    config.apply(weather={"units": units, **({"place": weather_here.words(place.called, 40), "lat": place.lat, "lon": place.lon}
                                             if place else {})})
    s.say("Getting the forecast...")
    weather_here.refresh(force=True)
    s.say(morning_recap._weather_line(time.time()) or
          "The forecast can't be reached right now. The town is saved, and it's asked for again when somebody wants to know.")
    return True


def weather_now(_: dict) -> str:
    now = weather_here.home()
    return (now["place"] or "on") if now else "off"


# ---- what to follow ----------------------------------------------------------------------------------

def team_names(teams: list[str]) -> list[str]:
    """What the teams that are followed are called, from what's kept."""
    got = dashboards.kept("scores")["got"]

    def called(team: str) -> str:
        row = got.get(f"team:{team}")
        name = (row.get("full") or row.get("name")) if isinstance(row, dict) else ""
        return str(name) if name else f"a team in {dash_scores.LEAGUES[team.partition(':')[0]][1]}"
    return [called(t) for t in teams]


def _unknown(tickers: list[str]) -> list[str]:
    """Those the quote service doesn't know. Raises if it can't be asked."""
    url, params = dash_markets.sources(tickers)["quotes"]
    known = dash_markets.parse_quotes(dashboards._fetch(url, params, False))
    return [t for t in tickers if t not in known]


def _teams():
    """The teams they follow after this, as {what the settings call it: its name}."""
    now = dashboards.follows("scores")
    teams = dict(zip(now, team_names(now)))
    first = ("The teams, news and stocks you pick here are what its scores, news and markets cards show, and the morning "
             "briefing. All of it is public, from sites like ESPN and CNBC.", "Teams first. Pick a league to add one.")
    while True:
        full = len(teams) >= dash_scores.MOST
        league = yield Question(
            "what to follow.teams", "Which league?", ONE_OF, keep="done", about=(
                *first, *((Now("You follow: " + ", ".join(teams.values()) + "."),) if teams else ()),
                *((Now(f"{dash_scores.MOST} teams is the most it can follow."),) if full else ())),
            picks=(*(() if full else (Pick(k, said, also=(k,)) for k, (_, said, _, _) in dash_scores.LEAGUES.items())),
                   *((Pick("over", "start over", Now("Takes them all off the list first."), ("clear",)),) if teams else ()),
                   Pick("done", "that's all", also=("done", "none", "no"))))
        first = ()
        if league == "done":
            return teams
        if league == "over":
            teams = {}
            continue
        said = dash_scores.LEAGUES[league][1]
        typed = yield Question("what to follow.team", f"Which {said} team?", keep="none", keep_says="goes back",
                               about=("Its city, its school or its name.",), **plain_words(40))
        if typed.lower() in NONE:
            continue
        try:                                  # the whole league's list is fetched, so nobody is told which team
            found = dashboards.find_team(league, typed)
        except Exception:                     # whatever was wrong with their answer
            first = ("ESPN's list of teams couldn't be reached. Try again in a bit, or go on without.",)
            continue
        if not found:
            first = (Now(f"There's no {said} team with \u201c{typed}\u201d in its name."),)
            continue
        if len(found) > 1:
            pick = yield Question("what to follow.which", "Which one?", ONE_OF, no=FROM_THE_LIST, picks=(
                *_found(((t["follow"], t["name"], "") for t in found[:20]), ("none of these",)),
                Pick("none", "none of these")))
            found = [t for t in found if t["follow"] == pick]
        teams.update({t["follow"]: t["name"] for t in found})


def _topics():
    names = {**{k: k for k in dash_news.TOPICS}, **{title.lower(): k for k, (title, _, _) in dash_news.TOPICS.items()},
             "technology": "tech"}

    def read(typed: str) -> list[str] | None:
        words = [re.sub(r"\s*news$", "", w).strip() for w in re.split(r",|\band\b", " ".join(typed.lower().split()))]
        words = [w for w in words if w]
        return None if not words or any(w not in names for w in words) else list(dict.fromkeys(names[w] for w in words))

    def fits(typed: str) -> str | None:
        return "none" if typed.lower() in NONE else ", ".join(read(typed) or ())
    every = ", ".join(dash_news.TOPICS)
    got = yield Question("what to follow.topics", "Which news?", keep=", ".join(dashboards.follows("news")) or "none", fits=fits,
                         about=(f"Headlines, by topic: {every}. Name the ones you want, with commas, or type none.",),
                         no=f"Any of these, with commas between: {every}. Or none.")
    return [] if got == "none" else read(got)


def _tickers(s: Session):
    now = dashboards.follows("markets")

    def read(typed: str) -> list[str]:
        return list(dict.fromkeys(w.replace("-", ".") for w in re.split(r"[,\s]+", typed.upper().replace("$", "")) if w))

    def fits(typed: str) -> str | None:
        if typed.lower() in NONE:
            return "none"
        got = read(typed)
        if got == now:
            return ", ".join(got)
        if len(got) > dash_markets.MOST:
            raise DoesntFit(f"{dash_markets.MOST} is the most it can follow.")
        return ", ".join(got) if all(dash_markets.FOLLOW_RE.match(t) for t in got) else None
    about = ("Stocks to watch, by the short names they trade under, like AAPL. The big indexes, oil, Bitcoin and Treasury "
             "rates are always there. It's only their prices: nothing about what you own. Type none for no stocks.",)
    while True:
        typed = yield Question("what to follow.stocks", "Which stocks?", keep=", ".join(now) or "none", fits=fits, about=about,
                               no="Their short names, with commas between, like AAPL, MSFT. Or none.")
        got = [] if typed == "none" else read(typed)
        new = [t for t in got if t not in now]
        if not new:
            return got
        try:
            wrong = _unknown(new)
        except Exception:                     # whatever was wrong with their answer
            s.say("Those couldn't be looked up just now, so they're saved as you typed them.")
            return got
        if not wrong:
            return got
        about = (Now("There's no price to be found for " + ", ".join(wrong) + ". Type the list again without, or as it "
                     "should be."),)


def follow(s: Session, part: str) -> Asking:
    new = {}
    if part in ("", "teams"):
        new["teams"] = list((yield from _teams()))
    if part in ("", "topics"):
        new["topics"] = yield from _topics()
    if part in ("", "tickers"):
        new["tickers"] = yield from _tickers(s)
    before = dashboards.follows("scores")
    config.apply(follow=new)
    if [t for t in new.get("teams", ()) if t not in before]:
        s.say("Getting their scores...")
        if dashboards.refresh("scores").get("failed"):
            s.say("Some of them didn't come through just now. It keeps trying.")
    s.say("Saved. The cards show it from now on.")
    return True


FOLLOWED = (Part("teams", "teams", lambda: ", ".join(team_names(dashboards.follows("scores"))) or "none"),
            Part("topics", "news topics", lambda: ", ".join(dashboards.follows("news")) or "none"),
            Part("tickers", "stocks", lambda: ", ".join(dashboards.follows("markets")) or "none"))


def follow_now(_: dict) -> str:
    counts = [len(dashboards.follows(p)) for p in ("scores", "news", "markets")]
    return ", ".join(f"{n} {one if n == 1 else one + 's'}" for n, one in zip(counts, ("team", "news topic", "stock")))


# ---- alert email -------------------------------------------------------------------------------------

def recap_ways() -> tuple[bool, bool]:
    """How the morning recap could reach them: a line with the briefing opened, and email."""
    return bool(morning_briefing.lines()), alerts.email_ready()


def ask_the_recap_again(s: Session, before: tuple[bool, bool]) -> None:
    """How it could reach them is another way now than when they answered."""
    if recap_ways() != before and "morning recap" in s.done:
        s.undo("morning recap")


def email(s: Session, part: str) -> Asking:
    ways = recap_ways()
    done = yield from _email(s)
    ask_the_recap_again(s, ways)
    return done


def _email(s: Session):
    now = alerts._email_settings()
    ready, there = alerts.email_ready(), saved(alerts.SECRET)
    address = now["address"] if now["server"] and alerts.is_address(now["address"]) else ""
    if address and there and not ready and alerts.tested():       # all that's left is hearing whether it came
        done = yield from _arrived(s, now)
        if done is not None:
            return done
    failed = False                            # the saved password was tried just now, and it doesn't work
    keep, about = address or "none", (
        "When you're away from this Mac, an email is how it tells you something needs you: a reminder that didn't go out, "
        "something that stopped working, a refused try at something only you may do. (Reaching your phone isn't built yet.)",
        "It sends from your own mail account to yourself, with a password you make just for this and can take back any time. "
        "It never reads your mail. Type none for no email.")
    while True:
        typed = yield Question("alert email", "Your email address:", keep=keep, about=about, no="An email address, please, or none.",
                               fits=lambda t: "none" if t.lower() in NONE else t if alerts.is_address(t) else None)
        if typed == "none":
            if address or there:
                config.apply(alert_email={"address": "", "server": "", "port": 587, "user": ""})
                credentials.forget(alerts.SECRET)
                setup_record.gone("key", "alert email password")
            s.say("No email, then. Its alerts show on this Mac only, and the self-check keeps that on its list.")
            return True
        if typed == address and ready and not (yield yes_no(
                "alert email.again", "Give it a new password and test it again?", False, about=(Now("It works already."),))):
            return True
        if alerts.domain(typed) in alerts.NO_PASSWORDS:
            why = "Microsoft doesn't let programs send from these addresses with a password any more, so this can't use one."
            if typed == address:              # the one that's saved: Return again would only say it again
                s.say(why + " It's left as it is, and no alert is emailed.")
                return False
            keep, about = address or "none", (why + " Another address of yours (Gmail, iCloud, Yahoo) works, or type none.",)
            continue
        new = yield from _server(typed, now)
        if new is None:
            keep, about = address or "none", ()
            continue
        same = there and typed == address and new == now and not failed
        known = alerts.provider(typed)
        password = yield Question(
            "alert email.password", "Paste it, or press Return:", HIDDEN, keep="",
            keep_says="uses the one that's saved" if same else "leaves this for later",
            about=(f"An app password, which {known.name} makes for one program at a time: {known.how}. Not the password you "
                   "read your mail with." if known else "The password for that sign-in. If your mail service offers app "
                   "passwords, make one just for this.",),
            fits=lambda t: t if t.isprintable() and 4 <= len(t) <= 200 else None, no="That doesn't look like a password.")
        if not password and not same:
            return alerts.email_ready()       # the one from before, if it works, still does
        typed_one = bool(password)
        password = ("".join(password.split()) if known else password) or credentials.get(alerts.SECRET)
        s.say("Sending you a test email...")
        why = alerts.try_email(new, password)
        if why:
            failed = failed or not typed_one
            keep, about = typed, (why, "Go through it once more, or press Return at the password to leave it for later.")
            continue
        credentials.put(alerts.SECRET, password)
        config.apply(alert_email=new)
        s.kept += 1                           # the test has gone: what's left is hearing whether it came
        setup_record.note("key", "alert email password", "the password your assistant emails you with, in a file of its own")
        done = yield from _arrived(s, new)
        if done is not None:
            return done
        now, address, there, ready, failed, keep, about = new, typed, True, False, False, typed, ()


def _server(address: str, now: dict):
    """How to send from that address: known, or asked. None goes back to the address."""
    known = alerts.provider(address)
    if known:
        return {"address": address, "server": known.server, "port": known.port, "user": ""}
    mine = now if now["address"] == address and alerts.is_server(now["server"]) else {}
    server = yield Question(
        "alert email.server", "Its outgoing mail server:", keep=mine.get("server") or None, about=(
            "Setup doesn't know that mail service's settings. Its help pages have them, under SMTP or outgoing mail: a "
            "server, like smtp.example.com, and a port. Type none to go back.",),
        fits=lambda t: "none" if t.lower() in NONE else t if alerts.is_server(t) else None,
        no="A server's name, please, like smtp.example.com, or none.")
    if server == "none":
        return None
    port = yield Question("alert email.port", "Its port:", keep=str(mine.get("port") or 587), no="A number: usually 587 or 465.",
                          fits=lambda t: t if t.isascii() and t.isdecimal() and 0 < int(t) < 65536 else None)
    user = yield Question("alert email.user", "The name it signs in with:", keep=mine.get("user") or address,
                          about=("Usually the whole address.",), **plain_words(100))
    return {"address": address, "server": server, "port": int(port), "user": "" if user == address else user}


def _arrived(s: Session, now: dict):
    """Whether the test email came. None: they want to change something."""
    got, about = "again", ("A test email has gone to you. Is it there? It can take a minute, and it may be in Junk.",)
    while got == "again":
        got = yield Question("alert email.arrived", "Did it arrive?", ONE_OF, about=about, keep="later", picks=(
            Pick("yes", says="Email alerts are on then."), Pick("again", "send another", also=("again",)),
            Pick("change", "change something", "The address, or its password.", also=("change",)),
            Pick("later", "not yet", "Leaves it for later. No alert is emailed until you say it came.", also=("no", "later"))))
        if got == "again":
            s.say("Sending another...")
            about = (alerts.try_email(now, credentials.get(alerts.SECRET)) or "Another one has gone to you. Is it there?",)
    if got == "yes":
        s.say(alerts.confirm_email())
    return None if got == "change" else got == "yes"


def email_now(_: dict) -> str:
    why = alerts.email_problem()
    return "on" if not why else "waiting to hear the test arrived" if why == alerts.NOT_ARRIVED else "off"


# ---- the morning recap -------------------------------------------------------------------------------

def _comes(at: str) -> float | None:
    """When today's comes, with that time. None: never, it's in quiet hours."""
    return morning_recap.time_today(time.time(), {"morning": {"at": at}})


def recap(s: Session, part: str) -> Asking:
    now, (lines, by_email) = morning_recap.settings(), recap_ways()
    if not lines and not by_email:
        if now["on"]:
            config.apply(morning={"on": False})
        s.say("There's no way for a morning recap to reach you yet, so it's off. It takes the morning briefing opened at the "
              "Mac (the Mac step), or email alerts that work (the step before). Once there's one, setup asks about this.")
        return True
    where = " and ".join(x for x in ("in the Mac's Messages" if lines else "", "by email" if by_email else "") if x)
    if not (yield yes_no("morning recap", "Send you one each morning?", bool(now["on"]), title="A morning recap", card=card(
            "Once a day, a few sentences: the weather, what it did overnight, what's waiting for you, and today's reminders. "
            "If you opened the morning briefing at the Mac, that's made with it.",
            "This Mac awake at the time, and the briefing opened at the Mac, or alert email that works.",
            "yes, if you like to start the day that way.",
            "When it goes in the Mac's Messages, anyone at the Mac can read it."),
            about=(Now(f"Yours would come {where}."),))):
        config.apply(morning={"on": False})
        return True

    def fits(typed: str) -> str | None:
        at = a_time(typed)
        if at and _comes(at) is None:
            raise DoesntFit("That's in quiet hours, which don't end until the next day. Pick an earlier time, or change quiet "
                            "hours first.")
        return at
    at = a_time(str(now["at"])) or "07:00"
    at = yield Question("morning recap.at", "What time?", fits=fits, keep=clock_words(at) if _comes(at) else None,
                        no="A time with AM or PM, please, like 7:00 AM.")
    mail = by_email and (not lines or (yield yes_no("morning recap.email", "Email it to you too?", bool(now["email"]))))
    note = now["priorities_note"]
    if lines and household.mac_level("notes") != household.OFF:
        note = yield from _list_note(note)
    config.apply(morning={"on": True, "at": at, "email": bool(mail), "priorities_note": note})
    comes = _comes(at)
    clock = clock_words(time.strftime("%H:%M", time.localtime(comes)))
    late = time.time() - comes
    had = morning_recap._state().get("day") == time.strftime("%Y-%m-%d", time.localtime(time.time()))
    if had or late >= morning_recap.LATE_S:
        when = f"tomorrow at {clock}"
    else:
        when = f"today at {clock}" if late < 0 else "in a minute or so, if your assistant is running"
    s.say(f"The next one comes {when}." + (" It waits for quiet hours to end." if clock_words(at) != clock else ""))
    return True


def _list_note(now: str):
    """The note with their own list, for the briefing to show the top of."""
    def path(typed: str) -> str:
        return typed if typed.endswith((".md", ".txt")) else typed + ".md"

    def fits(typed: str) -> str | None:
        if typed.lower() in NONE or typed == now:
            return typed
        if briefing_status.list_items({"morning": {"priorities_note": path(typed)}}) is None:
            raise DoesntFit("There's no such note in your notes folder. Type its name as it is in Obsidian (with its folder, like "
                            "Home/To do), or none.")
        return path(typed)
    got = yield Question("morning recap.list", "Which note?", keep=now or "none", fits=fits, about=(
        "Do you keep a to-do list in your notes? The briefing can show the top of it. Type the note's name, or none.",))
    return "" if got.lower() in NONE else got


def recap_now(_: dict) -> str:
    now = morning_recap.settings()
    at = a_time(str(now["at"]))
    return f"at {clock_words(at)}" if now["on"] and at else "off"
