# LinkedIn post draft: Boardwright 0.10.0

Draft only. Nothing is posted. Attach the launch video (16:9 or 1:1) natively, or the images below.

Images, in order:
1. `docs/img/kicad-chat.png`: the chat docked in KiCad's PCB Editor, a real answer
2. `docs/img/studio.png`: Studio, the side page with checks and live preview
3. `docs/img/pcb-style.png`: the new PCB style check circling a sharp corner
4. `docs/img/board-3d.png`: the example board

---

Prototyping a PCB should not take weeks.

The slow part is rarely the idea. It is finding out late that a part is out of stock, doing checks by hand, and having no undo when an AI edit goes wrong.

Boardwright is a KiCad add-on that takes a board from idea to fab files in 8 gated stages: spec, parts, power budget, schematic, layout, EMC, BOM, release. You chat with it inside KiCad. No stage opens until the last one passes.

New in 0.10.0:
- PCB style check: odd angles, sharp corners, stair-steps and stubs, with a picture that circles each one
- Studio live preview: the schematic and board refresh about 1.5 s after KiCad saves
- llms.txt: every doc, skill and tool in one file for any AI agent
- Grid router: a time limit, a memory cap and an honest "gave up" message instead of a hang
- Engine installer: checks tools first, says plainly when a computer is not supported, retries downloads
- Fixes from a full code review: gates that now fail when they should, a safer edit lock, keyboard access in the chat

What it does not do: it does not order boards, and it does not replace your own review. It stops at the release files.

Free and open source. 0.10.0 is out today.

Try it on your next board and tell me which stage breaks first.
https://github.com/Pratham7767/Boardwright

#KiCad #OpenSource #PCBDesign #Hardware #AI
