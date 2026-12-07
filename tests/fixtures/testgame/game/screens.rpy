# Minimal text-only screens so the fixture game needs no image assets.

define config.name = "renpy-mcp test game"
define config.version = "1.0"
define config.save_directory = "renpy-mcp-testgame"
define config.history_length = 250
define config.has_autosave = False
define config.window_icon = None

style default:
    size 24
    color "#ffffff"

screen say(who, what):
    window:
        id "window"
        background Solid("#000a")
        yalign 1.0
        xfill True
        ysize 200
        padding (40, 20)
        vbox:
            if who is not None:
                text who id "who" color "#ffcc66"
            text what id "what"

screen choice(items):
    vbox:
        xalign 0.5
        yalign 0.4
        spacing 10
        for i in items:
            textbutton i.caption action i.action

screen input(prompt):
    window:
        background Solid("#000a")
        yalign 1.0
        xfill True
        ysize 200
        padding (40, 20)
        vbox:
            text prompt
            input id "input"

screen main_menu():
    tag menu
    add Solid("#203040")
    vbox:
        xalign 0.5
        yalign 0.5
        spacing 20
        text config.name size 40
        textbutton "Start" action Start()
        textbutton "Quit" action Quit(confirm=False)

# Quit without the yes/no prompt (the fixture has no confirm screen).
define config.quit_action = Quit(confirm=False)

# Show the main_menu screen in the main-menu context, like a normal game.
label main_menu:
    call screen main_menu
    return
