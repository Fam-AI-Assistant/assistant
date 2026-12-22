# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the orb looks: what's kept, what fits, and each change by voice. The
orb's own side is in test_orb_pages.py."""
import json
import unittest

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import Case

from assistant import console, looks, private_logs


class Looks(Case):
    def test_nothing_kept_or_nonsense_is_the_usual_look(self):
        self.assertEqual(looks.now(), looks.USUAL)
        file = private_logs.owner_only(private_logs.HOME / "orb") / "looks.json"
        for wrong in ("[]", "no", '{"color": "red", "size": true, "clear": null, "speed": NaN}'):
            file.write_text(wrong)
            self.assertEqual(looks.now(), looks.USUAL, wrong)
        file.write_text('{"color": 20, "size": 5000, "clear": -3, "speed": 99.6}')
        self.assertEqual(looks.now(), {"color": 90, "size": 160, "clear": 0, "speed": 100})

    def test_only_what_changed_changes_and_its_the_owners_own_file(self):
        looks.save(color=140)
        looks.save(size=125, unknown=5)
        self.assertEqual(looks.now(), {**looks.USUAL, "color": 140, "size": 125})
        file = private_logs.HOME / "orb" / "looks.json"
        self.assertEqual(json.loads(file.read_text()), looks.now())
        self.assertTrue(private_logs.is_private(file))

    def test_no_pick_can_look_like_thinking_or_an_alert(self):
        low, high = looks.LIMITS["color"]
        for amber_or_red in (0, 34, 60, 345, 360):
            self.assertFalse(low <= amber_or_red <= high, amber_or_red)
        for name, color in looks.COLORS.items():
            self.assertTrue(low <= color <= high, name)
            self.assertEqual(looks.color_name(color), name)
        for low, high, usual in ((*looks.LIMITS[part], looks.USUAL[part]) for part in looks.USUAL):
            self.assertTrue(low <= usual <= high)

    def test_each_thing_that_can_be_said(self):
        for verb, now in (("color:purple", {"color": 265}), ("size:up", {"size": 115}), ("size:down", {"size": 100}),
                          ("clear:up", {"clear": 20}), ("clear:down", {"clear": 0}), ("clear:down", {"clear": 0}),
                          ("speed:up", {"speed": 150}), ("speed:down", {"speed": 100})):
            self.assertLessEqual(now.items(), looks.do(verb).items(), verb)
        for _ in range(9):
            looks.do("size:up")
        self.assertEqual(looks.now()["size"], 160)
        self.assertEqual(looks.do("usual"), looks.USUAL)
        for wrong in ("color:red", "size:sideways", "mood:up", ""):
            with self.assertRaises((ValueError, KeyError)):
                looks.do(wrong)

    def test_in_words(self):
        self.assertEqual(looks.words(), "blue, the usual size")
        looks.save(color=150, size=85, clear=30, speed=60)
        self.assertEqual(looks.words(), "green, 85 percent of its usual size, 30 percent see-through, moving slower than usual")


class Said(Case):
    def test_the_phrases(self):
        for verb, said in {
            "looks:color:green": ("Make the orb green.", "turn yourself green", "change the orb to green"),
            "looks:color:purple": ("make the orb purple",),
            "looks:size:up": ("make the orb bigger", "make yourself larger"), "looks:size:down": ("make the orb smaller",),
            "looks:clear:up": ("make the orb more see-through", "make the orb more transparent"),
            "looks:clear:down": ("make the orb less see-through", "make the orb more solid"),
            "looks:speed:up": ("make the orb move faster", "speed the orb up"), "looks:speed:down": ("slow the orb down",),
            "looks:usual": ("Put the orb back to normal.", "make the orb look normal again"),
            "panel:show:looks": ("Change how you look.", "show me how the orb looks"),
            "panel:show:pictures": ("show the pictures", "bring up the pictures"), "panel:close:pictures": ("hide the pictures",),
            "panel:show:usage": ("show me the plan meters",), "panel:close:usage": ("close the usage meters",),
        }.items():
            for s in said:
                self.assertEqual(console.match(s), verb, s)
                if verb.startswith("looks:"):
                    looks.do(verb.removeprefix("looks:"))        # each is something it can do

    def test_amber_and_red_arent_colors_it_can_be(self):
        for s in ("make the orb red", "make the orb amber", "turn yourself orange", "make the lamp green", "make the orb green tomorrow",
                  "show me pictures of dogs", "show me the pictures from the beach"):
            self.assertIsNone(console.match(s), s)


if __name__ == "__main__":
    unittest.main()
