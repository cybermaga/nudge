# Nudge

**The tutor that never gives you the answer.**

Nudge is a private AI tutor for teenagers (grades 7–12). When a student is stuck, Nudge asks the one question that gets them thinking again. If they are still stuck, it shows *how* to approach that kind of problem, never their answer. It runs entirely on a local machine: nothing a student types leaves the room.

Built for LOCAL HACK (Copernicus Berlin x AMD), 11 December 2026.

## Why
- Students who get stuck paste the task into a chatbot and copy the answer. In a field experiment with about 1,000 high-school students, unrestricted GPT-4 raised practice scores but **cut exam scores by 17%** once it was taken away; a tutor with learning safeguards avoided that harm ([Bastani et al., PNAS 2025](https://ideas.repec.org/a/nas/journl/v122y2025pe2422633122.html)).
- Many schools can't send students' work to cloud AI. Nudge runs offline, so student data never leaves the device.
- Teachers usually learn what didn't land only when they mark the test. Nudge shows them which topics confused the class, without names or transcripts.

## How it works for a student
1. Pick a subject and type what you're stuck on: a task, an attempt, or an argument.
2. **Nudge asks** one question.
3. Still stuck? **Show me how**: the method, with a similar example using different numbers or a different case.
4. Still stuck? **Explain differently**, as often as needed: simpler words, smaller steps, another example, an everyday picture. After a few tries Nudge suggests asking the teacher too.
5. **Got it ★**: done. The gold "on your own" counter only grows when you got it after just a question.

Students never see a score, a "wrong" mark, or labels for their mistakes. Nicknames are random, and how much help someone used is never shown to classmates.

## How it works for a teacher
The teacher page shows, per subject: active students, nudges given, attempts to get the answer, the thinking traps the class fell into, the most confusing topics, and a QR code for students to join. **Topics, not people:** no student text is stored.

## Pedagogy
Each rule maps to learning research:
- **Scaffolding** (Wood, Bruner & Ross, 1976): start with light help and give more only when the student is still stuck.
- **Process feedback** (Hattie & Timperley, 2007): comment on the step and the strategy, never on the person.
- **Hint abuse** (Aleven, Koedinger et al.): students click through hints to reach the answer, so the answer is never at the end of the hints.
- **Use AI, don't ban it**: the German education ministers' 2024 recommendation on AI in schools ([KMK](https://www.kmk.org/aktuelles/pressearchiv/mitteilung/bildungsministerkonferenz-verabschiedet-handlungsempfehlung-zum-umgang-mit-kuenstlicher-intelligenz-1.html)).

Nudge has not been tested in a classroom yet. The next step is a pilot, not a claim about grades.

## Run it
Requirements: Python 3.10+ and, for real AI answers, a local OpenAI-compatible model server (llama.cpp `llama-server` or AMD Lemonade Server) with a Qwen3.5-4B GGUF model (about 2.7 GB).

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
bash scripts/start_local_llama.sh      # local model on 127.0.0.1:8081
bash scripts/start_platform.sh         # Nudge on port 8010
```

Then open:
- Student: `http://<laptop-ip>:8010/student.html` (or scan the QR code on the teacher page)
- Teacher: `http://127.0.0.1:8010/teacher.html`

Without a model server, Nudge still runs in **offline backup mode**: a rule-based fallback, clearly labeled in the UI. On an AMD Ryzen AI laptop, see [deploy/amd/serve_ryzen_ai.md](deploy/amd/serve_ryzen_ai.md) and set `INFERENCE_PROFILE=amd_ryzen_ai`.

Tests: `.venv/bin/python -m pytest -q`

## Subjects
Each subject is a pack in `packs/<course_id>/`: `pack.json` (title, example questions), `sources.json` (the only facts Nudge may use, cited as `[S1]`…) and `rubric.json` (learning goal and typical thinking traps).
- `math_linear_equations`: getting x on its own
- `phone_ban_debate`: should phones be banned in schools? (arguing with evidence)
- `ai_cognition_seminar`, `macro_policy_causality`: the original demo packs

All pack sources are demo material written for this project, not real publications.

## Project structure
```
backend/     FastAPI server, inference router, answer-leak guard, packs, SQLite stats
frontend/    Nudge student, teacher and landing pages (no external requests)
frontend/legacy/   the original FlightMode Study Lab pages
packs/       subject packs
docs/        backend docs, Nudge backend spec, pitch and AMD notes
deploy/amd/  AMD ROCm and Ryzen AI deployment notes
```

## Status
- ✅ Student flow, teacher dashboard, school packs, offline backup mode
- 🔧 Backend support for "Show me how" modes, topic labels and the "Got it" counter: see [docs/NUDGE_BACKEND_SPEC.md](docs/NUDGE_BACKEND_SPEC.md). Until then, the frontend sends the instruction as text with the question, and the "most confusing topics" panel stays empty.
- 🗺️ Roadmap: run on AMD Ryzen AI with Lemonade, phone app, sync for the teacher dashboard across student laptops, classroom pilot.

## Credits
Backend and inference: FlightMode Study Lab (see [docs/FLIGHTMODE_BACKEND.md](docs/FLIGHTMODE_BACKEND.md)). Frontend, design, packs and pedagogy: the Nudge team.
