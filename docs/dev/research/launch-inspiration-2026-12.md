# Launch inspiration for Boardwright 0.10.0 (research, 2026-12-06)

Method and limits. Pages were read with a fetch tool that returns a summary, so exact wording is paraphrased unless in quotes. I could not watch videos or open X/LinkedIn posts (login walls, no video access). The Video and Posts sections therefore rest on written sources and are marked "unverified" where they are not first-hand. Star counts are the sidebar numbers seen on the fetch date; they change daily.

## Top 10 takeaways to copy

1. One-line promise first, no preamble. shadcn: "A set of beautifully designed components that you can customize, extend, and build on." Ollama: one tagline, then straight to Download. Boardwright: one sentence that says "idea to fab files" and "prototyping hardware becomes easier".
2. Quickstart you can state in minutes. atopile has a heading "Quickstart (2 minutes)" with four numbered steps; tscircuit is about three steps (npm install, `tsci dev`, open localhost). Boardwright needs a "Install in KiCad, then say what you want" quickstart of 3-4 steps with a time claim only if we measure it.
3. Show the product in the first screen. tscircuit embeds two videos under "Watch tscircuit in action" and clickable showcase images that link to live projects. kicad-jlcpcb-tools puts main-window screenshots near the top, plus animated GIFs per feature. Boardwright: a docked-chat-in-KiCad GIF directly under the tagline.
4. Show real output, including a photo of a manufactured board. tscircuit's showcase includes a manufactured-board photo and 3D renders. Flux's hero is a photo of an engineer holding a finished green board. Boardwright: a photo of the usb-sensor-test board that went through all 8 stages.
5. Name the install path people already use. kicad-jlcpcb-tools leads with KiCad Plugin and Content Manager install; kicad-happy lists one install block per agent (Claude Code, Codex, Copilot CLI, others). Boardwright: PCM first, then Claude Code plugin, then "any MCP client".
6. A short badge row, not a wall. tscircuit 5 badges, atopile 5 (PyPI, Docs, Packages, Discord, License), Freerouting 4 (release, downloads, license, code of conduct), kicad-happy 4. Supabase and Ollama use none. Use at most 4: release, license, KiCad versions, Discord/Discussions.
7. A "how it works" diagram plus one-line component list. Supabase has an SVG architecture diagram and one line per component. Boardwright: one diagram of the 8 gated stages with the gate idea ("a stage does not open until its check passes").
8. Be honest about limits; it earns trust in this niche. In the Copperhead Show HN thread (243 points, 113 comments per the summary) commenters pushed on re-import preserving manual routing, KiCad file-format dependence, and lowering quality standards. Boardwright's gates, undo history and "never invent a part number" rule answer exactly those; say so in a short "What it will not do" section.
9. Compare by listing, not attacking. Konnect has a small table against its predecessor (runtime, backend, skills, license). Quilter shows a manual vs automated timeline. Boardwright: a table "KiCad alone / MCP-only tools / Boardwright" on gates, live stock check, undo, EMC checks, runs inside KiCad.
10. A video of 30-60 s that is mostly the real product. Sources agree: show the product in the first seconds, screen capture is trusted by developers, end with one CTA (see Video section for sourcing).

## README section

Observed READMEs (all fetched 2026-12-06; star counts are sidebar numbers at that time).

| Project | Hero | First copy | Badges | Screenshots/media | Quickstart | Notes |
|---|---|---|---|---|---|---|
| tscircuit/tscircuit (3.1k stars) | H1 "tscircuit - React for Circuits", bold tagline "Design circuit boards with TypeScript and React." No logo seen | 3 short lines: open-source tool, describe parts in code, preview 2D/3D, export fab files | 5: Algora bounties x2, Discord, npm, stars | 2 video files under "Watch tscircuit in action"; clickable showcase images linking to live projects; schematic and PCB images | about 3 steps | 8 feature bullets, FAQ, sub-project table, credits to authors of example circuits |
| atopile/atopile (4.1k) | Logo with light/dark variants, H1 "Design circuit boards with code" | "Write hardware like software." language, compiler, toolchain | 5 | One editor screenshot right after intro | "Quickstart (2 minutes)", 4 steps | "Why atopile" 3 bullets, "How it works" 3 bullets, 7-stage "Where atopile fits in", list of 7 example projects |
| InteractiveHtmlBom (4.7k) | H1 plus small icon | Prose paragraphs, then "A demo is worth a thousand words." linking a live demo | none | no screenshots, a hosted demo instead | points to wiki | Shows that a live demo link can replace images; the README is thin by today's standard |
| Bouni/kicad-jlcpcb-tools (2.2k) | Title over plugin icon, funding buttons | One line: generates all files for JLCPCB fab and assembly, then bullets | KiCad v7-v10 support, workflow status | main window, parts library, details dialog, several animated GIFs | PCM custom repo or git clone, per-OS commands | Long usage sections per feature, contributor docs at the end |
| freerouting/freerouting (2.3k) | Social-preview banner, one-line tagline | Download link first, then intro (DSN in, SES out) | 4 | 6-step GUI walkthrough with screenshots | GUI, CLI, JAR, Docker | Integrations list (KiCad, Fusion, EasyEDA, tscircuit, others), API and MCP mention, sponsors |
| supabase/supabase (about 116k) | Centered logo light/dark, no banner or video | "Supabase is the Postgres development platform." | "Made with Supabase" badge near bottom | architecture SVG | defers to docs | Feature bullets each link to docs; explicit "not a 1-to-1 mapping of Firebase" |
| ollama/ollama (about 189k) | Centered logo, H1 | One tagline sentence about open models, local or cloud, privacy | none | none | Download per platform, about 10 lines of "Get started" | Huge "Community Integrations" list used as social proof |
| shadcn-ui/ui (about 130k) | Linked hero banner image | 3 lines: designed components you can customize; "Start here then make it your own."; "Open Source. Open Code." | none | none | defers to docs site | Extremely short README, docs elsewhere |

Adjacent, same-niche projects (closest competition; read these before launch):

- kicad-happy (aklofas): text-only banner, tagline "AI-powered design review for KiCad. Analyzes schematics, PCB layouts, and Gerbers." 4 badges incl. Awesome KiCad, per-agent install blocks, tables of 11 skills and analysis domains, a test-harness table with pass rates. URL: https://github.com/aklofas/kicad-happy (README fetched via https://cdn.jsdelivr.net/gh/aklofas/kicad-happy@main/README.md). Its strength is the dense, checkable tables; its weakness is no visuals.
- Konnect (mixelpixx): "AI-assisted PCB design for KiCAD 10", single Rust binary, "228 tools across 21 on-demand toolsets", comparison table, no demo media. Repository is archived and points to Konnect-EDA. URL: https://raw.githubusercontent.com/mixelpixx/konnect/HEAD/README.md
- Copperhead: Show HN "Hardware as Fast as Software"; key line "A loop, not a chatbot", pair-programming framing, free CLI with paid cloud. Summary: https://zeli.app/story/49610059.md
- Others seen in search results, not read: KiCad AI Router https://forum.kicad.info/t/kicad-ai-router-a-gate-verified-routing-finisher-for-kicad-10-gpl-3-0/72529 (also "gate-verified"), Boulder Hardware https://forum.kicad.info/t/boulder-hardware-open-source-claude-skills-that-generate-and-review-kicad-10-boards-feedback-wanted/72601, KiCad Agentic MCP https://forum.kicad.info/t/kicad-agentic-mcp-an-ai-assistant-that-edits-your-board-through-kicads-own-api-and-lets-kicad-decide-whether-the-result-is-good/71403, kicad-mcp-pro https://dev.to/oaslananka/i-built-kicad-mcp-pro-an-open-source-mcp-server-for-ai-assisted-kicad-workflows-3jn6, JLCPCB's own "KiCad MCP with Claude Code" tutorial https://jlcpcb.com/blog/kicad-mcp-how-to-design-a-pcb-with-claude-code. Implication: "AI + KiCad + MCP" is already crowded. The differentiators to lead with are the gated 8-stage process, live stock/lifecycle, safety/EMC checks, undo history, and the in-KiCad chat panel. "Gate-verified" is also used by KiCad AI Router, so wording should be distinct.

Commercial landing pages (for copy, not README style):

- Flux (https://www.flux.ai): headline "Create Hardware with AI", subhead "Flux helps you create your entire device, end to end.", CTA "Start Creating with AI", hero is a static photo of an engineer with a finished board (no hero video seen). Sections: describe idea, categories, social proof (claims such as "12x faster development" are Flux's own marketing; unverified), case study, Brainstorm / Design / Make, checks, closing CTA, FAQ. Three-word process framing is worth copying.
- Quilter (https://www.quilter.ai): "Physics-Driven AI That Automates PCB Layout", CTA "Talk to an Engineer", partner logos, one named testimonial, manual vs automated timeline, a capabilities table with honest feature status. The honest status table is the part to copy.

Sources for this section: https://github.com/tscircuit/tscircuit, https://github.com/atopile/atopile, https://github.com/openscopeproject/InteractiveHtmlBom, https://github.com/Bouni/kicad-jlcpcb-tools, https://github.com/freerouting/freerouting, https://github.com/supabase/supabase, https://github.com/ollama/ollama, https://github.com/shadcn-ui/ui

## Video section

First-hand evidence is thin: I could not play any video. What I could verify:

- Flux Copilot: press coverage describes a video where an engineer shows Copilot generating ideas and design options (https://www.electronicdesign.com/technologies/industrial/article/21264919/electronic-design-flux-releases-copilot-ai-powered-hardware-design-assistant) and a video explaining the functionality (https://www.allaboutcircuits.com/news/flux-upgrade-graduates-ai-assistant-ai-circuit-co-designer/). The official launch video itself was not found; length and structure unverified. Flux's current home page has no hero video (static photo).
- Quilter: Project Speedrun (Dec 2025) is the headline story: dual-PCB, 843-component Linux computer, reported to boot Debian on first attempt (https://venturebeat.com/ai/quilters-ai-just-designed-an-843-part-linux-computer-that-booted-on-the, https://www.techradar.com/pro/ai-designed-this-linux-computer-with-843-parts-and-dual-pcbs-in-just-a-week-and-it-even-booted-the-first-time). Lesson: one concrete, checkable outcome ("it booted first time") carries the story. A demo video with chapters for an RP2350 board exists per a summary page (https://www.pulse.bot/ai/video/pcb-layout-finished-10x-faster-with-ai-heres-how-7181f844-fbcc-40c5-b6a6-6b8f19f7eab8/); length unverified.
- tscircuit: README embeds two videos (file names tscircuit-usage-video.2.mp4 and whatistscircuit4.mp4); durations unverified.
- Cursor / Claude Code / Linear launch videos: not analysed (no secondary source found, no video access). Do not cite them as evidence.

Generic guidance found (vendor blogs, treat as soft):
- Hook in about 3 seconds; show the product within about 5 seconds; screen capture is what developers trust; 30-60 s for a dev tool (https://www.flowjam.com/blog/devtools-launch-video, https://dev.to/cvchelles/the-8-second-rule-why-most-saas-demos-lose-viewers-instantly-2elg).
- a16z speedrun founders' advice (https://speedrun.substack.com/p/how-to-make-a-viral-launch-video): lead with the product; Shortcut's video about 2 minutes, with a founder on screen for about 15 s then demo, half or more being product walk-through; one 23-second sped-up Claude-in-Blender demo with no narration worked by showing only the outcome; a bold one-line claim as hook (FLORA); repeat one key message; end with one CTA (Shortcut asked viewers to comment for an invite code, which worked on X and LinkedIn). Music was not discussed in that source; no music claims can be sourced here.

Pattern to adopt: outcome-first, one real session recorded start to finish and sped up, one message repeated, one CTA.

## Posts section (LinkedIn and X)

I could not open any individual LinkedIn or X post, so there are no verified high-performing examples or metrics. Verified indirect evidence only:

- Hacker News launches in this niche: Copperhead "Show HN: Copperhead - Hardware as Fast as Software" (243 points, 113 comments per summary), opening with what it is (open-source agent that designs, documents and verifies PCBs) and "A loop, not a chatbot" (https://zeli.app/story/49610059.md). Konnect posted 2026-10-14 as "AI-assisted PCB design for KiCad 10" (per search result; points unverified). Plain, literal titles; the thread then tests honesty about limits.
- LinkedIn advice (marketing blogs, soft): lead with the problem or journey, not a feature list; first line about 8 words; avoid "thrilled to announce"; short paragraphs; 3-5 hashtags; one benchmark claims launch posts have 0.43% median engagement vs 0.39% platform median, so format is not magic; show rather than link; plan a sequence over about two weeks (https://ligosocial.com/blog/how-to-write-a-linkedin-launch-post-templates-examples-and-best-practices-2025, https://docs.rs/crate/agent-launch/latest/source/prompts/linkedin.md).
- X: nothing sourced beyond the speedrun note that a video ending in "comment for an invite" worked on X and LinkedIn. Thread length and hashtag data: unverified.

## Recommendation block

### (a) README hero and structure outline

1. Logo (light/dark variants) + H1 "Boardwright".
2. Tagline: "Prototyping hardware becomes easier." Sub-line: "Free KiCad add-on and Claude Code plugin that takes a board from idea to fab files in 8 gated stages."
3. Badges (max 4): release 0.10.0, license, KiCad versions supported (state only what is tested), Discord or Discussions.
4. Hero GIF (10-15 s, under about 10 MB): chat panel docked in KiCad, a sentence typed, a board change appearing, a gate turning green. Beside it, a link "Watch the 60-second video".
5. Quickstart (3-4 steps, label with a time only if measured): install via KiCad PCM; open a project; open the Boardwright panel; type what you want. Second tab: Claude Code plugin; third: "any MCP client".
6. "How it works": diagram of 8 stages (spec, parts, power, schematic, layout, EMC, BOM, release) with gates between them; one line per stage.
7. Feature list, 6-8 bullets, each one line: in-KiCad chat panel; routing (Freerouting + KiCadRoutingTools); live LCSC/DigiKey stock and lifecycle; safety and EMC checks; undo history; MCP server; never invents part numbers ("unverified").
8. Real result: photo or render of a board taken through all 8 stages, with the report folder link.
9. Comparison table: KiCad alone / MCP-only KiCad tools / Boardwright (gates, supplier checks, undo, EMC, in-KiCad panel, free). Only claim what is verified in our own tests.
10. "What it does not do": does not order or publish; checks are not certification; you review the release files.
11. Docs, contributing, community, license, "Awesome KiCad" listing if accepted.

### (b) Launch video, 60-75 s, 16:9 (1920x1080), captions burned in, works muted

| # | Seconds | On screen | On-screen text |
|---|---|---|---|
| 1 | 0-4 | Cold open: finished board photo, then cut to empty KiCad window | "From idea to fab files." |
| 2 | 4-10 | Problem: sticky notes/datasheet tabs/stock-out error, fast cuts of real friction (out-of-stock part, DRC wall) | "Hardware prototyping is slow." |
| 3 | 10-18 | KiCad opens, Boardwright chat panel docked; user types the board request (real usb-sensor-test style prompt) | "Describe the board. Inside KiCad." |
| 4 | 18-28 | Stages 1-3 sped up: spec, parts picked, power budget; supplier stock/lifecycle check flags a part | "Live stock and lifecycle checks." |
| 5 | 28-38 | Schematic and layout appear; route runs; undo step shown | "Every edit is undoable." |
| 6 | 38-48 | Gates: EMC/safety report, a failing gate stops the run, fix, gate goes green | "Gated: no stage opens until the last one passes." |
| 7 | 48-56 | BOM report, release folder with Gerbers appears; real board photo | "Fab files, ready to review." |
| 8 | 56-64 | Same flow driven from another AI agent via MCP (split screen) | "Any AI agent via MCP." |
| 9 | 64-72 | End card: logo, URL, install line, "Free and open source" | "Prototyping hardware becomes easier. github.com/<repo>" |

Style: real screen capture, cursor follows action, one message repeated, no founder talking head required, optional quiet instrumental or no music (no sourced evidence on music). Do not use any speed or time-saving number unless measured on the recorded run.

Cuts: 1:1 (1080x1080) and 9:16 (1080x1920): crop to the KiCad panel and the board, re-lay captions larger and in the safe area, drop scene 8, keep 35-45 s (scenes 1, 3, 5, 6, 7, 9). Lead with the finished board in the first frame. Aspect-ratio specifics per platform are not sourced from this research; check each platform's current spec before export.

### (c) Post skeletons

LinkedIn (single post with the 16:9 or 1:1 video native, link in first comment or at end):

- Line 1 (about 8 words): "I got tired of hardware taking weeks." (variant: state the concrete outcome of the demo board.)
- Short paragraph: the problem you hit (stock-outs found late, checks done by hand, no undo).
- Short paragraph: what Boardwright does in one breath: 8 gated stages, chat inside KiCad, live stock checks, safety/EMC checks, undo history.
- One honest line: what it does not do (does not order, does not replace review).
- "Free and open source. 0.10.0 is out today."
- CTA: one link, one ask ("Tell me which stage breaks on your board").
- 3-5 hashtags: #KiCad #OpenSource #PCBDesign #Hardware #AI.

X thread (5-7 posts, video in post 1):

1. Hook + video: "Prototyping hardware just got easier. Boardwright 0.10.0: idea to fab files, inside KiCad. Free, open source."
2. The problem in one sentence + screenshot of the chat panel.
3. The 8 stages as one image (diagram from README).
4. Three features, one line each: live stock/lifecycle, safety/EMC gates, undo.
5. "Works with any agent": MCP server snippet.
6. What it does not do (honesty post).
7. CTA: link, install line, ask for feedback. Pin the thread.

Also plan a Show HN: plain literal title (e.g. "Show HN: Boardwright - gated idea-to-fab-files workflow for KiCad with AI"), first comment explaining design decisions and limits, since that thread type attracted limits and file-format questions in the Copperhead example above.
