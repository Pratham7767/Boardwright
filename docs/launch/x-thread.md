# X thread draft: Boardwright 0.10.0

Draft only. Nothing is posted. Each post is under 280 characters.

---

**1/7** (attach the launch video)
Prototyping hardware just got easier.

Boardwright 0.10.0: idea to fab files, inside KiCad. Free and open source.

**2/7** (attach `docs/img/kicad-chat.png`)
The slow part of a PCB is rarely the idea. It is the stock-out you find late, the checks done by hand, and no undo. Boardwright is a chat inside KiCad that runs the whole flow with you.

**3/7** (attach `docs/launch/stages.png`)
8 gated stages: spec, parts, power, schematic, layout, EMC, BOM, release.
No stage opens until the last one passes.

**4/7** (attach `docs/img/pcb-style.png`)
New: a PCB style check. Odd angles, corners under 90 degrees, stair-steps, stubs. It circles each one on a picture of your board.

**5/7** (attach `docs/img/studio.png`)
Also new:
- Studio live preview, refreshes ~1.5 s after KiCad saves
- llms.txt for any AI agent
- Router with a time limit and an honest "gave up"
- Installer that checks before a 150 MB download

**6/7**
Works with any agent through MCP. And what it does not do: it does not order boards, and it does not replace your review. It stops at the release files.

**7/7**
Install the KiCad add-on, open a board, start chatting.
github.com/Pratham7767/Boardwright

Tell me which stage breaks on your board.
