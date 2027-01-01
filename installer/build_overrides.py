"""
Verified, hand-checked install rules for the curated mod builds.

Why this exists
---------------
`build_directives.parse_directives` reads the build guide's prose with regexes.
That is the right default for 190-odd mods, but prose is ambiguous and a wrong
guess here does not produce a tidy error - it produces a broken game. Auditing
the KOTOR 1 Spoiler-Free guide line by line turned up cases where the parser is
actively harmful, for example:

* High Quality Blasters: the guide says to RENAME w_ionrfl_04 to w_ionrfl_004.
  The parser read the sentence as a delete list and would have deleted both the
  original and the renamed file.
* JC's Jedi Tailor: the parser saw "compatibility patch" and would have installed
  the 100% Brown patch, which is only correct if you picked Cloaked Jedi Robes'
  100% Brown option. The guide recommends Brown-Red-Blue Alternative.
* Ranges ("delete m36aa_01_lm0 through m36aa_01_lm2") only ever yielded the
  first and last file, silently leaving the middle ones in place.

So: every entry below is transcribed from the guide by hand and supersedes the
parsed value for the fields it names. Fields it does not name keep whatever the
parser produced. Anything the guide leaves to player taste (robe colour, neck
style) is set to the guide's own stated recommendation, and anything the guide
does not state is left alone rather than guessed at.

Keys are DeadlyStream file ids. Mods hosted elsewhere use "guide:<name>" (see
installer/mod_ids.py), so a rule only ever applies to the mod it names, wherever
the guide moves it. The [n] comments are positions at the time of writing.

Source: https://kotor.neocities.org/modding/mod_builds/k1/spoiler-free
"""

from dataclasses import replace

# Layer numbers mirror the guide's own ordering. They exist so a partial install
# (some mods missing) still applies what it has in the right sequence.
LAYER_FIXES        = 0    # dialogue/bugfix groundwork
LAYER_COMMUNITY    = 1    # K1CP - the master dependency for most later mods
LAYER_AREA         = 2    # area/environment texture packs
LAYER_NPC          = 3    # NPC and creature appearance
LAYER_PC           = 4    # player character cosmetics
LAYER_ANTAGONIST   = 5    # key antagonist textures
LAYER_CLOTHING     = 6    # clothing and armour
LAYER_ROBES        = 7    # the Jedi robes chain
LAYER_COMPANION    = 8    # companion appearance
LAYER_HAWK         = 9    # Ebon Hawk base textures
LAYER_SKYBOX       = 10   # skyboxes and cockpit
LAYER_EFFECTS      = 11   # beam/fire/ice effects
LAYER_UI_COSMETIC  = 12   # animated and UI cosmetics
LAYER_WEAPONS      = 13   # lightsaber and weapon appearance
LAYER_CONTENT      = 14   # gameplay and restored-content mods
LAYER_LATE         = 15   # mods that depend on earlier ones
LAYER_PATCHES      = 16   # cross-mod compatibility patch packs
LAYER_WIDESCREEN   = 17   # widescreen and menu work
LAYER_CLEANUP      = 18   # duplicate-texture cleanup, must be last


def _r(*pairs):
    """Readability helper for rename pairs."""
    return list(pairs)


# ---------------------------------------------------------------------------
# Rules shared by both KOTOR 1 builds
# ---------------------------------------------------------------------------
# The two cutscene packs are alternatives - the guide says use one or the other.
# Rescaled comes in eight variants (four screen sizes at 30 and 60fps), about
# 16 GB each. Which one to get is the player's choice, so there is no
# download_only here: the app asks before it downloads anything.
K1_CUTSCENES_RESCALED = {
    "layer": LAYER_CONTENT,
    "skip_if": ["KOTOR Remastered Cutscenes"],
    "note": "30fps strongly recommended - crashes are linked to the 60fps "
            "versions. Files go to the movies folder, not Override.",
}
K1_CUTSCENES_REMASTERED = {
    "layer": LAYER_CONTENT,
    "skip_if": ["K1 Cutscenes Rescaled"],
    "note": "Alternative to K1 Cutscenes Rescaled - use one cutscene pack, not "
            "both. The title crawl movie does not play with this pack.",
}


# The two guides use different downloads for Juhani. Both have this option,
# which leaves her head to Juhani Real Cathar Head.
K1_JUHANI = {
    "layer": LAYER_CLOTHING,
    "namespace_preferences": ["Body and lightsaber"],
    "requires_patch": True,
}

# Ajunta Pall Unique Appearance: the one mod where the patch runs BEFORE the main
# files. After it, only one of the two skin folders is wanted. The loose files next
# to them (appearance.2da, heads.2da...) would undo the patch. The folder names have
# to be the full ones: "Transparent" matches nothing, and then everything is copied.
K1_AJUNTA_PALL = {
    "layer": LAYER_FIXES,
    "patch_first": True,
    "player_choice": True,
    "file_only": ["Transparent Skins", "Non-Transparent Skins"],
    "file_except": [],
    "optional_folders": ["Sith Eyes"],
    "note": "Patch runs first, then only the skin you pick is copied. Files in the "
            "mod's root folder are skipped.",
}

# Revamped FX has its own version of some textures from the two effect mods before it.
# The guide calls it an alternative to them and leaves it to the player whether it
# replaces theirs. It advises against everything in the Optional folder.
K1_REVAMPED_FX = {
    "layer": LAYER_EFFECTS,
    "alternative_to": ["260", "455"],       # Hi-Res Beam Effects, HD Fire and Ice
    "file_except": ["Optional"],
    "note": "Asks whether it may replace the effects you already have from Hi-Res Beam "
            "Effects and HD Fire and Ice. Its optional files are left out.",
}

# The guide wants this mod for the shield effect and advises against the KOTOR 2
# swoop model, which is what the other three options add.
K1_K2_SWOOPS = {
    "layer": LAYER_NPC,
    "namespace_preferences": ["K1 Vanilla with K2 shield"],
    "player_choice": True,
}

# The guide offers other outfits for the two heads of the academy. The mod's fourth
# extra (Tariga) only undoes a change for people who use a mod the guide does not have.
K1_BACK_IN_BLACK = {
    "layer": LAYER_CLOTHING,
    "option_questions": [
        ("what should Master Uthar wear?", "Robes, like the other Sith",
         [("Black Sith uniform", "Uthar Uniform Option"),
          ("Silver armor", "Uthar Armor Option")]),
        ("what should Yuthura Ban wear?", "Robes, like the other Sith",
         [("Black Sith uniform", "Yuthura Uniform Option")]),
    ],
    "note": "Asks if you want other outfits for Master Uthar and Yuthura Ban.",
}

# The spoiler-free guides use Senni Vek Restoration, so the patch for the other version
# of that mod never fits. The names are too alike for the app to tell them apart.
K1_MALE_TWILEKS_RESTORATION = {"option_except": ["Senni Vek's Ambush Compatibility"]}


def _yavin_hangar(size: str) -> dict:
    """Yavin Station Hangar has its skybox textures in every size of HQ Cockpit Skyboxes.
    Only the size that build uses may go in. The guide does not ask for the other door."""
    sizes = {"S": "512x512 (S)", "M": "1024x1024 (M)", "L": "1536x1536 (L)", "XL": "2048x2048 (XL)"}
    return {
        "namespace_preferences": [], "multi_run": False,
        "file_except": [*(name for s, name in sizes.items() if s != size),
                        "Option - Alternate Airlock Door", "Source Scripts"],
        "note": "Asks if you want the visible hangar forcefield.",
    }


K1_COMPANIONS = {
    "1213": {"layer": LAYER_PC, "download_variant": ["v2"],
             "file_except": ["Version1Looks", "V1 Looks"]},
    "702": {"layer": LAYER_COMPANION},

    # "Delete before moving" means leave the portrait in the download.
    # Clear the parsed deletion so an earlier mod's portrait stays in Override.
    "1001": {"layer": LAYER_COMPANION, "pre_install_delete": [],
             "file_except": ["PO_phk47.tga"]},
    "1894": {"layer": LAYER_COMPANION, "pre_install_delete": [],
             "file_except": ["po_pt3m33.tga"]},
    "1133": {"layer": LAYER_COMPANION, "pre_install_delete": [],
             "download_only": ["Carth Onasi (new clothes).rar"],
             "download_ignore": ["Carth Onasi.rar", "Vurt"],
             "file_except": ["PO_pcarth3.tga"]},
    "2031": {"layer": LAYER_COMPANION, "pre_install_delete": [],
             "download_only": ["ZaalbarHD.rar"],
             "download_ignore": ["Vurt", "Visual Resurgence"],
             "file_except": ["po_pzaalbar3.tga"]},

    # HD Canderous Ordo and its linked patch supply the body and clothes.
    # Quanon supplies only the head. The same split applies to Jolee and Fen.
    "1123": {"layer": LAYER_COMPANION, "requires_patch": True,
             "download_only": ["Canderous OrdoHD (new clothes).rar"],
             "download_ignore": ["Canderous Ordo.rar", "Vurt"]},
    "941": {"layer": LAYER_COMPANION, "requires": ["1123"],
            "file_only": ["P_CandH01.tga"]},
    "1935": {"layer": LAYER_COMPANION},
    "guide:fen-s-jolee": {"layer": LAYER_COMPANION,
                          "download_ignore": ["iconic", "recolor"],
                          "file_only": ["P_joleeh01.tga", "P_joleeh01.txi"]},
}

# Taris Reskin: only Part 1 and Part 2, and the sky textures must go first. The
# archive names its folders Taris_Tex_Part1, Taris_Tex_Part2, SithBase and
# Dantooine_Estates, so those exact names are matched (the guide's wording,
# "Part 1" and "Sith Base", matches nothing and would install everything). The
# guide says to delete the sky files "sorted by name" from LTS_sky0001 to
# LTS_SKY0005, which takes in the two "Fix" files that sort between them.
K1_TARIS_RESKIN = {
    "layer": LAYER_AREA,
    "file_only": ["Taris_Tex_Part1", "Taris_Tex_Part2"],
    "file_except": ["Dantooine_Estates", "SithBase",
                    "LTS_Bsky01.tga", "LTS_Bsky02.tga",
                    "LTS_sky0001.tga", "LTS_Sky0001Fix.tga",
                    "LTS_sky0002.tga", "LTS_sky0003.tga",
                    "LTS_sky0004.tga", "LTS_Sky0004Fix.tga",
                    "LTS_sky0005.tga"],
    "requires_patch": True,
}

# JC's Republic Soldier Fix: the Override folder, plus only the soldier class
# clothing (PFBBL/PMBBL) from the "Player Clothing" folder next to it.
K1_REPUBLIC_SOLDIER_FIX = {
    "file_only": [],
    "also_copy": ["Player Clothing/PFBBL*", "Player Clothing/PMBBL*"],
    "note": "Both components installed, so Republic Soldier's New Shade must "
            "use Options 3 and 5.",
}
# Which options are right depends on whether JC's fix is installed.
K1_REPUBLIC_NEW_SHADE = {
    "multi_run_options": ["Option 3", "Option 5"],
    "options_without": ("1180", ["", "Option 2"]),
    "multi_run": True,
    "namespace_preferences": [],
    "note": "Options 3 and 5 go with JC's Republic Soldier Fix. Without that mod, "
            "the main files and Option 2 are used.",
}

# With K1CP installed, only the pillar facing fix is wanted: K1CP already
# contains the lighting fix, which is the main option of this mod.
K1_PILLAR_FIX = {
    "namespace_preferences": ["pillar facing", "pillar"],
    "multi_run": False,
    "multi_run_options": [],
    "note": "Only the pillar facing fix - K1CP already includes the lighting fix.",
}

# ---------------------------------------------------------------------------
# KOTOR 1 Spoiler-Free build
# ---------------------------------------------------------------------------
# Each value is a dict of Directives field names -> verified value, plus the
# optional pseudo-field "note" (free text shown to the player, never acted on).
K1_SPOILERFREE: dict[str, dict] = {
    **K1_COMPANIONS,

    # -- Layer 0: dialogue and bugfix groundwork ---------------------------

    # [1] dialog.tlk goes to the GAME ROOT, not Override. The guide recommends
    # the PC Response Moderation variant.
    "1313": {
        "layer": LAYER_FIXES,
        "namespace_preferences": ["PC Response Moderation", "Response Moderation"],
        "note": "dialog.tlk is replaced at the game root, not in Override.",
    },

    # [2] Ships a separate loose-file patch that must also be applied.
    "349": {"layer": LAYER_FIXES, "requires_patch": True},

    # [4] Everything from Straight Fixes / Resolution Fixes / Aesthetic
    # Improvements, plus "Things what bother me" EXCEPT the Sith uniform files.
    # The Bugfix folder is deliberately skipped - a later mod applies it.
    "1333": {
        "layer": LAYER_FIXES,
        "file_except": [
            "N_AdmrlSaulKar.mdl", "N_AdmrlSaulKar.mdx",
            "N_SithComF.mdl", "N_SithComF.mdx",
            "N_SithComM.mdl", "N_SithComM.mdx",
            "Bugfix",
        ],
    },

    # [5]
    "824": K1_AJUNTA_PALL,

    # -- Layer 1: the community patch, master dependency -------------------

    # [6] K1CP. HoloPatcher, then its loose-file patch on top.
    "1258": {
        "layer": LAYER_COMMUNITY,
        "requires_patch": True,
        "note": "K1CP is the master dependency - almost every later mod's "
                "'community patch compatible' option assumes it is installed.",
    },

    "2456": {"layer": LAYER_COMMUNITY, "requires": ["1258"]},

    # [8] Main install, then re-run for the K1CP compatibility option.
    "1426": {
        "layer": LAYER_COMMUNITY,
        "requires": ["1258"],
        "multi_run_options": ["", "K1CP compatibility"],
        "multi_run": True,
        "prefer_compatible": False,
    },

    # -- Layer 2: area texture packs (Nexus-hosted) ------------------------
    # All of these want the .tpc variant, not .tga.

    "guide:ultimate-korriban-high-resolution":  {"layer": LAYER_AREA, "download_only": ["tpc"], "requires_patch": True,
                 "note": "Download the .tpc variant. The 'requires Kexikus's "
                         "skyboxes' warning is fine - HQ Skyboxes II is installed later."},
    "guide:ultimate-kashyyyk-high-resolution": {"layer": LAYER_AREA, "download_only": ["tpc"]},
    "guide:ultimate-tatooine-high-resolution": {"layer": LAYER_AREA, "download_only": ["tpc"]},
    "guide:ultimate-dantooine-high-resolution": {"layer": LAYER_AREA, "download_only": ["tpc"]},
    "guide:ultimate-endar-spire-plus": {"layer": LAYER_AREA, "download_only": ["tpc"]},
    "guide:ultimate-manaan-high-resolution": {"layer": LAYER_AREA, "download_only": ["tpc"]},

    # [15] Ultimate Taris - two files must go before the copy, and the guide
    # notes visual bugs unless Quanon's Taris reskin (entry 91) is also used.
    "guide:ultimate-taris-high-resolution": {
        "layer": LAYER_AREA,
        "download_only": ["tpc"],
        "pre_install_delete": ["LSI_win01.tpc", "LSI_box01.tpc"],
        "note": "Known visual bugs unless Taris Reskin (entry 91) is also installed.",
    },

    # [16] Ultimate Character Overhaul - 2x .tpc build, patches come later (176).
    "guide:ultimate-character-overhaul": {
        "layer": LAYER_AREA,
        "download_variant": ["2x", "tpc"],
        "note": "Main package only - the UCO compatibility patches are entry 176.",
    },

    "guide:ultimate-unknown-world-high-resolution": {
        "layer": LAYER_AREA,
        "download_only": ["tpc"],
        "pre_install_delete": ["LUN_blst01.tpc", "LUN_blst02.tpc"],
    },

    "guide:korriban-sith-art": {"layer": LAYER_AREA, "note": "Download and install both files."},
    "guide:deadeye-duncan-on-manaan": {"layer": LAYER_AREA},

    # -- Layer 3-4: NPC and player cosmetics -------------------------------

    "2013": {"layer": LAYER_UI_COSMETIC},

    # [21] Optional green KOTOR 2-style specialty cards - guide leaves it to
    # taste, so the optional folder is not auto-applied.
    "1361": {"layer": LAYER_UI_COSMETIC, "file_except": ["green"],
             "note": "The 'green' KOTOR 2-style card folder is optional; not applied."},

    "1547": {"layer": LAYER_PC},
    "1857": {"layer": LAYER_PC},
    "1843": {"layer": LAYER_PC},
    "1837": {"layer": LAYER_PC},
    "1738": {"layer": LAYER_PC},
    "1762": {"layer": LAYER_PC, "namespace_preferences": ["upscale"]},

    "guide:high-poly-grenades": {"layer": LAYER_NPC,
                 "note": "Required by Grenades and Mines HD (entry 122)."},

    # [29] Readme is wrong; copy the Creatures folder, previews excluded.
    "1190": {"layer": LAYER_NPC, "file_only": ["Creatures"],
             "file_except": ["Gizka.jpg"]},

    "1023": {"layer": LAYER_NPC},
    "2188": {"layer": LAYER_NPC},
    "2220": {"layer": LAYER_NPC},
    "2517": {"layer": LAYER_NPC},

    # [34] This one wants .tga, NOT .tpc - the opposite of the Ultimate packs.
    "2514": {"layer": LAYER_NPC, "download_variant": ["tga"], "requires_patch": True},

    # [35] Slim or original necks: the player is asked, and entry 111 follows.
    "1430": {"layer": LAYER_NPC},

    "982":  {"layer": LAYER_NPC, "download_only": ["hd_twilek_female.rar"]},

    # [37] Only the six NPC Replacement files - the Optional subfolder is left
    # out here, but IS applied later by the UCO patches (entry 176).
    "1087": {"layer": LAYER_NPC, "file_only": ["NPC Replacement"],
             "file_except": ["optional"]},

    "1480": {"layer": LAYER_NPC},
    "guide:calo-nord-recolor": {"layer": LAYER_NPC},

    # -- Layer 5: antagonists ---------------------------------------------

    # [40] Skip the .tga download entirely, and skip N_DarthMalak01.tga because
    # CineMalak (entry 41) supplies that texture.
    "980": {
        "layer": LAYER_ANTAGONIST,
        "player_choice": True,      # red or blue eyes
        "download_ignore": [".tga"],
        "file_except": ["N_DarthMalak01.tga"],
        "note": "N_DarthMalak01.tga is deliberately not installed - CineMalak "
                "provides it in the next step.",
    },

    # [41] A bare .tga, not an archive. Must land after HD Darth Malak.
    "2787": {"layer": LAYER_ANTAGONIST, "requires": ["980"]},

    "2350": {"layer": LAYER_ANTAGONIST, "rename_base_copies": "PMBJ01"},
    "2164": {"layer": LAYER_ANTAGONIST},
    "1962": {"layer": LAYER_ANTAGONIST},
    "guide:random-hd-ui-elements": {"layer": LAYER_UI_COSMETIC},

    # -- Layer 6: clothing --------------------------------------------------

    # [47] Delete three textures, then duplicate N_CommM0801 as N_CommM08.
    "2516": {
        "layer": LAYER_CLOTHING,
        "download_ignore": ["txi.rar"],
        "pre_install_delete": ["n_commm07.tga", "N_CommMD01.tga", "N_CommM08.tga"],
        "rename_copies": [("N_CommM0801", "N_CommM08.tga")],
    },

    "guide:jao": K1_JUHANI,

    # [50] K1CP-compatible option, then the outfits the player picks.
    "1293": {**K1_BACK_IN_BLACK, "requires": ["1258"], "prefer_compatible": True},

    # -- Layer 7: the Jedi robes chain -------------------------------------

    # [51] The guide leaves the robe style to the player and recommends this one.
    # Entries 52 and 186 follow whatever was picked here.
    "1378": {
        "layer": LAYER_ROBES,
        "namespace_preferences": ["Brown-Red-Blue Alternative", "Brown-Red-Blue"],
    },

    # [52] The 100% Brown compatibility patch is run after the main option, and
    # ONLY if 100% Brown was chosen above (see Pipeline._wants_addon).
    "1477": {
        "layer": LAYER_ROBES,
        "requires": ["1378"],
        "prefer_compatible": False,
        "namespace_preferences": [],
        "multi_run": True,
        "multi_run_options": [],
    },

    "2357": {"layer": LAYER_ROBES, "requires": ["1378"],
             "file_only": ["Jedi Robes Override"]},
    "2019": {"layer": LAYER_ROBES, "requires": ["1378"]},

    # -- Layer 8: companions and props -------------------------------------

    "2442": {"layer": LAYER_NPC},
    "2277": {"layer": LAYER_NPC, "download_only": ["Kiosk HD 15.03.2024"],
             "requires_patch": True},
    "2909": {"layer": LAYER_NPC, "requires": ["2277"]},
    "2441": {"layer": LAYER_NPC},
    "2435": {"layer": LAYER_NPC},
    "2434": {"layer": LAYER_WEAPONS},
    "2729": K1_K2_SWOOPS,

    "2430": {"layer": LAYER_WEAPONS, "download_only": ["Stun baton HD"],
             "download_ignore": ["stunbaton 2025"]},

    "2302": {"layer": LAYER_NPC,
             "note": "Crashes on MacOS and possibly Linux. Fine on Windows."},

    "2382": {"layer": LAYER_NPC,
             "note": "Base install vs Vurt retexture is player preference; "
                     "the base install is used."},

    "2252": {"layer": LAYER_NPC},
    "2383": {"layer": LAYER_NPC, "requires": ["1258"]},
    "2371": {"layer": LAYER_NPC},
    "2475": {"layer": LAYER_NPC},

    # [69] Both the texture and its .txi must go - the parser only caught the .tga.
    "2471": {"layer": LAYER_NPC,
             "pre_install_delete": ["N_CommF02.tga", "N_CommF02.txi"]},

    "2801": {"layer": LAYER_NPC},
    "2806": {"layer": LAYER_NPC},
    "2056": {"layer": LAYER_NPC},
    "2559": {"layer": LAYER_NPC},

    "2808": {"layer": LAYER_CLOTHING, "requires": ["1258"], "prefer_compatible": True},
    "1262": {"layer": LAYER_UI_COSMETIC},
    "1125": {"layer": LAYER_AREA,
             "download_only": ["hd_kt_400_military_droid_carrier_and_lethisk_class_armed_freighter.rar"]},
    "2785": {"layer": LAYER_NPC},

    # -- Layer 9-10: Ebon Hawk, skyboxes, cockpit --------------------------

    "guide:vurt-s-k1-hi-res-ebon-hawk-retexture": {"layer": LAYER_HAWK,
                 "rename_copies": [("LDA_EHawk01", "M36_EHawk01.tga")]},

    # [86] "to override" first, then Animated Monitors overwrites it.
    "2036": {"layer": LAYER_HAWK,
             "note": "Copy 'to override' first, then 'Animated Monitors' over the top."},

    # [87] Medium textures - the guide warns large ones risk save corruption.
    "938": {
        "layer": LAYER_SKYBOX,
        "namespace_preferences": ["Medium"],
        "download_variant": ["m"],
        "note": "Medium textures recommended: very large cockpit textures slow "
                "Ebon Hawk loads and risk save corruption.",
    },

    # [88] Main option first. The visible forcefield is asked about.
    # The resolution folder must match the HQ Cockpit Skyboxes size (Medium),
    # after which five vanilla textures are removed.
    "2068": {
        **_yavin_hangar("M"),
        "layer": LAYER_SKYBOX,
        "requires": ["938"],
        "post_install_delete": ["ebo_yab.tga", "ebo_yaf.tga", "ebo_yal.tga",
                                "ebo_yar.tga", "ebo_yat.tga"],
        "note": "Asks if you want the visible hangar forcefield. Also apply "
                "the Vurt Ebon Hawk patch if entry 85 is installed.",
    },

    "2258": {"layer": LAYER_HAWK},
    "2247": {"layer": LAYER_HAWK,
             "note": "The version without overlays is recommended."},

    # [91] Taris Reskin - see K1_TARIS_RESKIN (the K1 Full build has it at 92).
    "guide:taris-reskin": K1_TARIS_RESKIN,

    "guide:high-quality-starfields-and-nebulas": {"layer": LAYER_SKYBOX},

    # [93] The plain K1 archive only. All three lightmap textures go, not just
    # the endpoints of the range. Then the model-fix patch (2796).
    "723": {
        "layer": LAYER_SKYBOX,
        "download_only": ["HQSkyboxesII_K1.7z"],
        "pre_install_delete": ["m36aa_01_lm0.tga", "m36aa_01_lm1.tga",
                               "m36aa_01_lm2.tga"],
        "requires_patch": True,
    },
    "2796": {"layer": LAYER_SKYBOX, "requires": ["723"]},

    # [94] Main install, then only the compat folders that apply to this build:
    # K1CP forcefield, HQ Skyboxes, Yavin Station Hangar.
    "2354": {
        "layer": LAYER_SKYBOX,
        "requires": ["723", "2068", "1258"],
        "prefer_compatible": False,
        "namespace_preferences": [],
        "note": "Apply the main install, then the 'Leviathan - K1CP Forcefield', "
                "HQ Skyboxes and Yavin Station Hangar compatibility folders.",
    },

    # -- Layer 11: effects --------------------------------------------------
    # Note: the Spoiler-Free guide lists Hi-Res Beam Effects, HD Fire and Ice
    # AND Revamped FX together. Where they have the same texture, the player picks.

    "260": {"layer": LAYER_EFFECTS},
    "455": {"layer": LAYER_EFFECTS, "requires": ["260"]},
    "2193": {"layer": LAYER_EFFECTS},
    "1129": {"layer": LAYER_UI_COSMETIC},
    "2581": K1_REVAMPED_FX,

    "1925": {"layer": LAYER_UI_COSMETIC},
    "2222": {"layer": LAYER_UI_COSMETIC},
    "1398": {"layer": LAYER_UI_COSMETIC},
    "916":  {"layer": LAYER_UI_COSMETIC},

    # -- Layer 13: weapons --------------------------------------------------

    "1846": {"layer": LAYER_WEAPONS, "namespace_preferences": ["standard"],
             "note": "Only the standard install option is tested by the build."},
    "2506": {"layer": LAYER_WEAPONS, "requires": ["1846"]},

    # [106] Override folder first; the yellow/green disruptor optional folder is
    # player taste and is not applied.
    "1271": {"layer": LAYER_EFFECTS, "file_except": ["optional"],
             "note": "Optional yellow/green disruptors not applied."},

    "1899": {"layer": LAYER_WEAPONS},

    # -- Layer 14: content and gameplay ------------------------------------

    "1856": {"layer": LAYER_CONTENT, "note": "English only."},
    "375":  {"layer": LAYER_CONTENT},
    "guide:senni-vek-restoration": {"layer": LAYER_CONTENT},

    # [111] The main part, then what goes with the necks picked at entry 35 and
    # with the version of the Senni Vek mod (see Pipeline._patch_runs).
    "2228": {**K1_MALE_TWILEKS_RESTORATION, "layer": LAYER_LATE, "requires": ["1430"]},

    "2108": {"layer": LAYER_CONTENT},
    "908":  {"layer": LAYER_CONTENT},
    "2473": {"layer": LAYER_CONTENT},
    "guide:jcde": {"layer": LAYER_CONTENT, "file_only": ["dan13_dorak.dlg"],
                  "note": "English only. Only dan13_dorak.dlg is installed."},
    "guide:j-dialogue-restoration": {"layer": LAYER_CONTENT},
    "1402": {"layer": LAYER_CONTENT,
             "note": "Incompatible with Steam Deck. Fine on desktop."},
    "guide:ldd": {"layer": LAYER_CONTENT, "note": "English only."},
    "1270": {"layer": LAYER_CONTENT},
    "827":  {"layer": LAYER_CONTENT},
    "2522": {"layer": LAYER_CONTENT},

    # [122] The full 001-004 range, not just the endpoints.
    "2409": {
        "layer": LAYER_LATE,
        "requires": ["guide:high-poly-grenades"],
        "pre_install_delete": ["ii_trapkit_001.tga", "ii_trapkit_002.tga",
                               "ii_trapkit_003.tga", "ii_trapkit_004.tga"],
    },

    "2281": {"layer": LAYER_CONTENT},
    "2284": {"layer": LAYER_CONTENT, "requires": ["1258"], "prefer_compatible": True},
    "2225": {"layer": LAYER_CONTENT},
    "1487": {"layer": LAYER_CONTENT},
    "324":  {"layer": LAYER_CONTENT, "note": "English only."},
    "2214": {"layer": LAYER_CONTENT, "namespace_preferences": ["option 2"],
             "note": "Guide recommends option 2."},
    "guide:taris-rapid-transit": {"layer": LAYER_CONTENT, "note": "English only."},
    "2739": {"layer": LAYER_CONTENT},
    "1439": {"layer": LAYER_CONTENT},

    # [132] The most fiddly mod in the build:
    #   1. delete keblastore.utm from the mod's own tslpatchdata first
    #   2. the patcher reports exactly one error - that is expected
    #   3. rename w_ionrfl_04.* to w_ionrfl_004.* afterwards (NOT delete)
    #   4. then remove five superseded files from Override
    "861": {
        "layer": LAYER_LATE,
        "pre_patch_delete": ["keblastore.utm"],
        "tolerate_patcher_errors": True,
        "rename_after": _r(("w_ionrfl_04.mdl", "w_ionrfl_004.mdl"),
                           ("w_ionrfl_04.mdx", "w_ionrfl_004.mdx")),
        "post_install_delete": ["w_rptnblstr_004.mdl", "w_rptnblstr_004.mdx",
                                "w_blstrpstl_006.mdl", "w_blstrpstl_006.mdx",
                                "g1_w_rptnblstr01.uti"],
        "note": "One patcher error is expected. w_ionrfl_04 is RENAMED to "
                "w_ionrfl_004 - it must not be deleted.",
    },

    # [133] Main install plus two optional re-runs, both of which apply here
    # (Loadscreens in Color and HQ Blasters are both in this build).
    "1878": {
        "layer": LAYER_LATE,
        "requires": ["916", "861"],
        "multi_run": True,
        "note": "English only. Re-run twice more for the Loadscreens in Color "
                "and High Quality Blasters optional installs.",
    },

    "947":  {"layer": LAYER_CONTENT},
    "1555": {"layer": LAYER_CONTENT},
    "2379": {"layer": LAYER_CONTENT, "note": "English only."},
    "1124": {"layer": LAYER_CONTENT},
    "guide:sentinel-sneak-attack-with-multiclassing": {"layer": LAYER_CONTENT},
    "guide:thematic-the-one": {"layer": LAYER_CONTENT},
    "guide:sawl": {"layer": LAYER_CONTENT, "requires_patch": True,
                  "note": "Install the base mod, then copy the patch file to Override."},
    "2792": {"layer": LAYER_CONTENT},
    "guide:hsi": {"layer": LAYER_CONTENT},
    # The spoiler-free download labels Regular "USE THIS ONE" and both
    # alternatives "DO NOT USE". The other options can break the story.
    "guide:bdb": {"layer": LAYER_CONTENT, "namespace_preferences": ["Regular"]},
    "1404": {"layer": LAYER_CONTENT},
    "guide:bendak-bounty-non-darkside-option": {"layer": LAYER_CONTENT,
                  "note": "English only. A single loose file - copy it straight to Override."},
    "1427": {"layer": LAYER_CONTENT},
    "2723": {"layer": LAYER_CONTENT,
             "note": "Full / lite / ultra lite is player preference; Full is used."},
    "1747": {"layer": LAYER_CONTENT},

    "1545": {"layer": LAYER_LATE, "requires": ["1258"], **K1_PILLAR_FIX},

    # [150] The Ithorian patch applies because Dark Hope's Ithorians HD (64) is
    # in this build.
    "2309": {"layer": LAYER_LATE, "requires": ["2382"], "requires_patch": True},

    "1289": {"layer": LAYER_CLOTHING},
    "1179": {"layer": LAYER_NPC},
    "guide:djc": {"layer": LAYER_CONTENT},
    "guide:jre": {"layer": LAYER_CONTENT},
    "guide:dodonna-s-transmission": {"layer": LAYER_CONTENT,
                  "namespace_preferences": ["Revisited"]},
    "guide:movie-style-endgame-holograms": {"layer": LAYER_CONTENT,
                  "note": "Crashes on MacOS and possibly Linux. Fine on Windows."},
    "1736": {"layer": LAYER_CONTENT},
    "guide:movie-style-final-planet-holograms": {"layer": LAYER_CONTENT},
    "guide:droid-unique-vo": {"layer": LAYER_CONTENT},

    # [160]/[161] Ajunta Pall's sword chain.
    "541": {"layer": LAYER_WEAPONS,
            "file_except": ["Weapon Model Overhaul"],
            "note": "Use the version that is NOT for the Weapon Model Overhaul."},
    "1338": {"layer": LAYER_WEAPONS, "requires": ["541"],
             "namespace_preferences": ["VarsityPuppet", "Rece"],
             "prefer_compatible": False},

    # [162] Option A only. The extra-textures re-run is explicitly discouraged
    # because UCO's upscales are better.
    "1454": {
        "layer": LAYER_CONTENT,
        "namespace_preferences": ["Option A"],
        "multi_run": False,
        "multi_run_options": [],
        "note": "Option A only - do NOT re-run for the extra textures; UCO's "
                "upscaled versions are higher quality.",
    },

    # [163]/[164] The blaster pair. The guide's recommended Multifire option is
    # 2 or 3, which makes "Blaster Pistol & Blaster Rifle + Critical" the
    # matching JC's Blaster Adjustment option.
    "guide:multifire-and-autofire-and-finesse": {"layer": LAYER_CONTENT,
                  # Not asked: JC's Blaster Adjustment is set up for this pick.
                  "namespace_preferences": ["option 2", "option 3"], "player_choice": False,
                  "note": "Guide recommends option 2 or 3."},
    "2827": {
        "layer": LAYER_LATE,
        "namespace_preferences": ["Blaster Pistol & Blaster Rifle + Critical",
                                  "Blaster Pistol and Blaster Rifle"],
        "note": "Chosen to match Multifire and Autofire option 2/3. With "
                "option 1 the correct pick would be 'Blaster Pistol + Critical'; "
                "with no Multifire at all, the full install.",
    },

    "312":  {"layer": LAYER_WEAPONS},
    "2231": {"layer": LAYER_WEAPONS},
    "guide:dtl": {"layer": LAYER_CONTENT},
    "2008": {"layer": LAYER_CONTENT, "note": "English only."},
    "681":  {"layer": LAYER_EFFECTS},
    "2321": {"layer": LAYER_CONTENT},
    "1866": {"layer": LAYER_CONTENT},
    "2502": {"layer": LAYER_CONTENT},

    # [173] Combined install; the Patch folder is only for K2 Force Powers for K1.
    "2759": {"layer": LAYER_CONTENT,
             "namespace_preferences": ["combined", "Treat Injury"],
             "file_except": ["Patch"],
             "note": "Combined 'Alignment Affects Force Powers + Treat Injury "
                     "Affects Force Healing' install. Patch folder skipped."},

    # [174] The guide gives two paths. Widescreen: install last, after the
    # widescreen menus, plus the HR Menu Patch matching your resolution.
    # Not widescreen: "install the base mod only at this point" - which is
    # automatable, so it is not left as a manual step. The HR Menu Patch is
    # excluded because it is meaningful only alongside the widescreen menus.
    "guide:galaxy-map-fix-pack-and-hr-menu-patch-situational": {
        "layer": LAYER_WIDESCREEN,
        "file_except": ["HR Menu Patch"],
        "note": "Base mod only (no widescreen menus installed). If you later "
                "apply the UniWS widescreen patch and the HR Menus mod, also "
                "copy the HR Menu Patch file for your resolution to Override.",
    },

    # -- Layer 16: cross-mod patch packs -----------------------------------

    # [176] The UCO patch set, applied in the guide's stated order and only for
    # the mods actually in this build.
    # Which patches and files to leave out depends on the mods the player has;
    # that is read from the guide's text (see _parse_companion_files).
    "guide:ultimate-character-overhaul-patches": {"layer": LAYER_PATCHES, "requires": ["guide:ultimate-character-overhaul"]},

    # [177] and [178] follow from each other.
    "1180": {"layer": LAYER_PATCHES, **K1_REPUBLIC_SOLDIER_FIX},
    "1365": {"layer": LAYER_PATCHES, **K1_REPUBLIC_NEW_SHADE},

    # [179] 2x .tpc. The guide's cleanlist is applied by the app itself (see
    # installer/cleanlist.py), so cleaner.bat never has to be run.
    "2659": {"layer": LAYER_PATCHES, "download_variant": ["2x", "tpc"]},

    # -- Layer 17: widescreen ----------------------------------------------

    # [180] The 4GB patch is done by the app, on a copy of the program file,
    # after the widescreen patches (it must come last, and a Steam program
    # file needs the unprotected one first - see installer/exe_setup.py).
    "guide:4gb-patcher": {"layer": LAYER_WIDESCREEN, "tool_step": "laa"},

    "guide:turret-cockpit-widescreen": {"layer": LAYER_WIDESCREEN},
    # Also applies the UniWS widescreen patch, which the high resolution menus
    # patch needs first, and copies the menu files for the player's screen.
    "1159": {"layer": LAYER_WIDESCREEN, "tool_step": "hrmenus"},
    "1226": {"layer": LAYER_WIDESCREEN},
    "1742": {"layer": LAYER_UI_COSMETIC},

    # [185] The one mod that must never overwrite existing files.
    "1815": {"layer": LAYER_UI_COSMETIC,
             "namespace_preferences": [".tpc", "tpc"],
             "no_overwrite": True,
             "note": "For this mod only: do not overwrite existing files."},

    # [186] The folder that matches the robe style picked at entry 51 is used
    # (see Pipeline._follow_choice).
    "2303": {"layer": LAYER_UI_COSMETIC,
             "requires": ["1378"],
             "file_only": ["JC's Cloaked Jedis"],
             "file_except": ["Effix"],
             "note": "The Effix folder is for a mod not in this build."},

    "2025": {"layer": LAYER_UI_COSMETIC},
    "1792": {"layer": LAYER_WIDESCREEN},
    "1173": {"layer": LAYER_WIDESCREEN},

    # [190]/[191] Two cutscene packs - the guide says use one or the other.
    "2380": K1_CUTSCENES_RESCALED,
    "guide:kotor-remastered-cutscenes": K1_CUTSCENES_REMASTERED,

    # -- Layer 18: cleanup, must be last -----------------------------------

    # [175] Duplicate .tga/.tpc pairs crash the game. The app removes them itself
    # at the end of every install (installer/texture_dedupe.py), so the guide's
    # interactive .bat is never needed. Matched by name in the pipeline.
    "guide:remove-duplicate-tga-tpc-or-an-sh-file-for-linux-mac-users": {"layer": LAYER_CLEANUP},
}


# Mutual exclusions and cross-mod facts that are not per-mod directives.
K1_SPOILERFREE_NOTES = {
    "effects_not_exclusive": (
        "Unlike the K1 Full build, the Spoiler-Free build installs Hi-Res Beam "
        "Effects, HD Fire and Ice AND Revamped FX together. The player picks "
        "which one wins where they have the same texture."
    ),
    "cutscenes_exclusive": (
        "K1 Cutscenes Rescaled (190) and KOTOR Remastered Cutscenes (191) are "
        "alternatives. Install one only."
    ),
    "final_step": (
        "Remove Duplicate TGA/TPC (175) must be the very last step, after every "
        "other mod including widescreen. Skipping it can crash the game."
    ),
    "steam_4gb": (
        "The 4GB Patcher (180) must come after the widescreen patches. The app "
        "does all of these on a copy of swkotor.exe, in the right order."
    ),
}


# The full build installs in page order, so it ignores layers in shared rules.
K1_FULL = {
    **K1_COMPANIONS,
    "824": K1_AJUNTA_PALL,
    "980": {"player_choice": True},     # HD Darth Malak: red or blue eyes
    "1669": K1_JUHANI,
    "1545": K1_PILLAR_FIX,
    "1293": K1_BACK_IN_BLACK,
    "2068": _yavin_hangar("M"),
    "2729": K1_K2_SWOOPS,
    "2581": K1_REVAMPED_FX,
    "1909": {"download_only": ["Random HD UI Elements.zip"], "download_ignore": ["T3M4 Request"]},
    # The Light archive calls the optional player portrait folder "PCs".
    "1929": {"download_only": ["Stylized_Portraits_KOTOR_Light.7z"],
             "download_ignore": ["Stylized Portraits by Tinman888.zip"],
             "file_except": ["PCs", "PC"]},
    "guide:taris-reskin": K1_TARIS_RESKIN,
    "guide:4gb-patcher": {"tool_step": "laa"},
    "1180": K1_REPUBLIC_SOLDIER_FIX,
    "1365": K1_REPUBLIC_NEW_SHADE,
    "1159": {"tool_step": "hrmenus"},
    "2380": K1_CUTSCENES_RESCALED,
    "guide:kotor-remastered-cutscenes": K1_CUTSCENES_REMASTERED,
}


def _checked(*file_ids: str) -> dict:
    """The spoiler-free rules for mods the mobile guides have the same text for. Without
    the prerequisites, some of which are not in the mobile builds."""
    return {i: {k: v for k, v in K1_SPOILERFREE[i].items() if k not in ("requires", "layer")}
            for i in file_ids}


# Both mobile builds: shorter lists of the same mods. They install in page order, into
# a copy of the game on the computer, which the player then moves to the phone.
# Mods not named here are read correctly from the guide's text.
K1_MOBILE = {
    **_checked("1087", "1293", "1333", "1338", "1454", "1477", "1846", "541", "723", "861",
               "2354", "2729", "2759", "2827", "guide:multifire-and-autofire-and-finesse"),
    "824": K1_AJUNTA_PALL,
    "1545": K1_PILLAR_FIX,
    "1180": K1_REPUBLIC_SOLDIER_FIX,
    "1365": K1_REPUBLIC_NEW_SHADE,
    "guide:taris-reskin": K1_TARIS_RESKIN,
    # Unlike on PC, the guide advises against the upscaled version.
    "1762": {"namespace_preferences": [], "file_only": ["VANILLA"]},
    # The skybox textures have to be the size of HQ Cockpit Skyboxes, Small on phones.
    "2068": _yavin_hangar("S"),
    "1878": {"multi_run": True,
             "note": "The voices in this mod do not play on phones. The text is still shown."},
    "guide:case-sensitivity-fix-or-terminal-line-commands-for-non-windo": {
        "tool_step": "lowercase"},
}
K1_FULL_MOBILE = {
    **K1_MOBILE,
    "1669": K1_JUHANI,
    "1929": K1_FULL["1929"],
    # Base option only. The patches in the download are for the Dantooine extra.
    "1199": {"namespace_preferences": ["Base Installation"], "prefer_compatible": False,
             "download_ignore": ["Compatibility_Patch"]},
}
K1_SPOILERFREE_MOBILE = {
    **K1_MOBILE,
    **_checked("guide:bdb", "guide:dodonna-s-transmission", "guide:jao", "guide:jcde",
               "guide:sawl"),
    "2228": K1_MALE_TWILEKS_RESTORATION,
}

# Both KOTOR 2 mobile builds start from an empty folder: Mobile TSLRCM brings the files
# the patchers need, and the rest of the game stays on the phone. Mods not named here are
# read from the guide's text, as in the PC builds of KOTOR 2.
_K2_MOBILE_TSLRCM = ["TSLRCM Standalone (mobile)"]      # the usual option crashes phones
_K2_KORRIBAN_ARRIVAL = {
    # Phones keep the lip movements in another place, so the patcher cannot add these.
    "tolerate_patcher_errors": True, "copy_after": [".lip"],
    "note": "The patcher reports missing lips files. That is expected, and the app puts "
            "them in the right place.",
}
_K2_COCKPIT_WINDOWS = {
    "namespace_preferences": [],
    "file_except": ["Coruscant Jedi Temple by deathdisco", "Korriban Distorted Model Fix",
                    "M4-78", "M4-78 with HQ Skyboxes II",
                    "Telos Polar Academy Hangar Skybox by DarthParametric", "Script Source"],
}
_K2_MINOR_FIXES = {"namespace_preferences": [], "file_except": ["Straight Fixes"]}
K2_MOBILE = {
    "1801": {"game_base": "dlc/mods_{language}"},
    # The K2 Community Patch has the better version of these two. One area it changes
    # (401dxn.rim) is not in Mobile TSLRCM, so the patcher always reports one error.
    "1793": {"keep_existing": ["231teld.mdl", "231teld.mdx"], "tolerate_patcher_errors": True,
             "note": "The patcher reports one error, for an area that is only on your phone. "
                     "That is expected, and everything else in the mod is installed."},
    # Upscaled textures are not for phones.
    "2242": {"option_except": ["[Optional] Upscaled Textures"]},
    "2198": {"file_except": ["Optional - Upscaled Textures"]},
    "452": {"file_except": ["1 - Narrow Waist"], "copy_after": ["3 - Alternate Texture"],
            "note": "Uses the body and the texture the guide recommends."},
    "guide:remove-duplicate-tga-tpc-or-an-sh-script-for-linux-users": {
        "post_install_delete": ["CM_baremetal.tga", "CM_baremetal.txi"]},
    "guide:case-sensitivity-fix-or-terminal-line-commands-for-non-windo": {
        "tool_step": "lowercase"},
}
K2_FULL_MOBILE = {
    **K2_MOBILE,
    "296": {"multi_run": True, "multi_run_options": [
        "1 - Kaevee Removal, Part 1", "1 - Kaevee Removal, Part 2", "2 - Saedhe's Head",
        "4 - Atton at the End", "5 - Kreia-Atris Dialogue Tweak",
        "6 - Trayus Mandalore Conversation", "Extras - 1 - Trayus Sith Lord Masks"]},
    "428": {"namespace_preferences": _K2_MOBILE_TSLRCM},
    "250": _K2_KORRIBAN_ARRIVAL,
    "1215": _K2_MINOR_FIXES,
    "2355": {**_K2_COCKPIT_WINDOWS, "download_only": ["Reskin Friendly"]},
    "931": {"namespace_preferences": [], "download_only": ["Low Resolution TPC"]},
    "2695": {"namespace_preferences": ["Default Installation"]},
    "344": {"manual_only": True,
            "manual_reason": "Pick the outfits you like from the pictures on the mod's page. "
                             "Only those for the player, Mira, the Disciple and Atton work on "
                             "phones. Copy the files for the player to the Override folder, and "
                             "run the installer in the folder of each companion."},
}
K2_SPOILERFREE_MOBILE = {
    **K2_MOBILE,
    "guide:tslrcm-tweak-pack": {"multi_run": True, "multi_run_options": [
        "1 - Kaevee Removal, Part 1", "1 - Kaevee Removal, Part 2", "2 - Saedhe's Head",
        "4 - Atton at the End", "5 - Dialogue Tweak", "6 - Mandalore Conversation",
        "Extras - 1 - [SLM]"]},
    "guide:ee": {"namespace_preferences": _K2_MOBILE_TSLRCM},
    "guide:eka": _K2_KORRIBAN_ARRIVAL,
    "guide:jc-s-minor-fixes": _K2_MINOR_FIXES,
    "guide:transparent-cockpit-windows-tsl": _K2_COCKPIT_WINDOWS,
    "guide:consistent-bastila-recognition": {"namespace_preferences": ["Default Installation"]},
}

# Builds whose every entry above has a layer. Only these are sorted by layer: in
# any other build a mod with a layer would be pushed behind all those without one.
LAYERED_BUILDS = frozenset({"k1_spoilerfree"})

BUILD_OVERRIDES = {
    "k1_spoilerfree": K1_SPOILERFREE,
    "k1_full": K1_FULL,
    "k1_full_mobile": K1_FULL_MOBILE,
    "k1_spoilerfree_mobile": K1_SPOILERFREE_MOBILE,
    "k2_full_mobile": K2_FULL_MOBILE,
    "k2_spoilerfree_mobile": K2_SPOILERFREE_MOBILE,
    "k2_full": {"2503": {
        "download_only": [],
        "namespace_preferences": [],
        "resolution_companions": ["_mods"],
        "note": "Choose one resolution; also download its matching mods pack. "
                "Select only the cutscenes for mods you use during installation.",
    }},
}
BUILD_OVERRIDES["k2_spoilerfree"] = BUILD_OVERRIDES["k2_full"]

BUILD_NOTES = {
    "k1_spoilerfree": K1_SPOILERFREE_NOTES,
}

# Field names that replace the parsed value outright rather than merging.
_SCALAR_FIELDS = {
    "prefer_compatible", "patch_first", "requires_patch", "multi_run",
    "rename_base_copies", "tolerate_patcher_errors", "no_overwrite",
    "layer", "manual_only", "manual_reason", "tool_step", "player_choice",
}


# Rules that are true of a mod wherever it is used: what its installer does, what
# its files are called, which mod it replaces. A custom build that contains the
# mod gets these too. Everything else (options, prerequisites, files to leave out)
# was chosen for one build's set of mods and stays with that build.
SHARED_FIELDS = frozenset({
    "tool_step", "resolution_companions", "tolerate_patcher_errors",
    "rename_after", "pre_patch_delete", "no_overwrite", "skip_if", "optional_folders",
    "option_questions", "alternative_to",
})


def _shared_rule(file_id: str) -> dict:
    for table in BUILD_OVERRIDES.values():
        rule = table.get(file_id)
        if rule:
            return {k: v for k, v in rule.items() if k in SHARED_FIELDS}
    return {}


def lookup(build_key: str, file_id: str = "") -> dict:
    """Return the curated rule dict for a mod, or {} when there is none."""
    if not build_key or not file_id:
        return {}
    if build_key.startswith("custom_"):
        return _shared_rule(file_id)
    return BUILD_OVERRIDES.get(build_key, {}).get(file_id, {})


def unmatched_rules(build_key: str, file_ids) -> list[str]:
    """Rules for mods the guide no longer lists, usually because it renamed one."""
    present = set(file_ids)
    return [key for key in BUILD_OVERRIDES.get(build_key or "", {}) if key not in present]


def apply(dirs, build_key: str, file_id: str = ""):
    """
    Overlay the curated rules for a mod onto parsed directives.

    List fields are REPLACED, not appended: the whole point of a curated entry
    is that the audited list is the correct one, and merging would let a bad
    regex capture back in. Scalars are replaced too. Fields the entry does not
    mention keep their parsed value.
    """
    return apply_rule(dirs, lookup(build_key, file_id))


def apply_rule(dirs, rule: dict):
    changes = {}
    for key, value in rule.items():
        if key == "note" or not hasattr(dirs, key):
            continue
        changes[key] = list(value) if isinstance(value, list) else value
    if not changes:
        return dirs
    updated = replace(dirs, **changes)
    note = rule.get("note")
    if note and note not in updated.manual_notes:
        updated.manual_notes = [*updated.manual_notes, note]
    return updated


def layer_position(mod) -> tuple:
    """Sort key for a layered build: its install layer, then its place on the page."""
    return mod.directives.layer or 0, mod.guide_index or mod.install_order
