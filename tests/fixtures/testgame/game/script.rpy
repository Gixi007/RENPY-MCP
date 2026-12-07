# A tiny game used by the renpy-mcp integration tests. It exercises dialogue,
# menus (including a disabled choice), text input, variables, a deliberate
# script error and several endings.

define e = Character("Eileen")
define n = Character("Narrator")

default trust = 0
default player_name = "Player"
default has_key = False

label start:
    e "Welcome to the {b}test{/b} game."
    $ player_name = renpy.input("What is your name?", default="Player", length=20).strip() or "Player"
    e "Nice to meet you, [player_name]."

    menu:
        e "Where do you want to go?"

        "The library":
            $ trust += 1
            jump library

        "The garden":
            jump garden

        "The locked door" if has_key:
            jump secret

label library:
    e "The library is quiet."
    $ has_key = True
    e "You found a key!"
    jump crossroads

label garden:
    e "The garden is full of flowers."
    menu:
        "Smell the flowers":
            $ trust += 2
            e "They smell lovely."
        "Step on the flowers":
            $ trust -= 1
            e "That was rude."
    jump crossroads

label crossroads:
    menu:
        "Go back to the start" if not has_key:
            jump start
        "Open the locked door" if has_key:
            jump secret
        "Trigger a bug":
            jump buggy
        "Go home":
            jump ending_home

label buggy:
    e "Something is about to go wrong..."
    $ broken = undefined_variable + 1
    e "The game kept going after the error."
    jump ending_home

label secret:
    e "You opened the secret door. Trust is [trust]."
    jump ending_secret

label ending_home:
    n "You went home. THE END."
    return

label ending_secret:
    n "You found the secret ending. THE END."
    return

label never_reached:
    e "Nobody can get here."
    return
