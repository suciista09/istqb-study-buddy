# PRD: ISTQB Study Buddy v1

Owner: CEO (Suci) · 29 Dec 2026 · Live version with diagrams: https://claude.ai/artifact/6p6dotVnt4vKPCpTQ2BNXg

## Problem and goal

Testers preparing for ISTQB exams study from long PDF syllabi and have only one to four official sample exams per certification. General AI chatbots answer from general knowledge, so their answers can drift from what the syllabus says, and the exam is marked against the syllabus.

**Goal:** a study buddy that answers questions and makes practice quizzes only from the official ISTQB syllabi, cites the section for every answer, and lets students practise on the real sample exams. v1 covers CTFL 4.0.1, CT-AI 2.0 and CT-GenAI 1.1.

## Target users

| User | Need | Main feature |
| --- | --- | --- |
| Tester preparing for CTFL | Understand the concepts and practise until confident | Ask, practice quiz with new questions |
| Experienced tester moving into AI testing (CT-AI, CT-GenAI) | Quick, trustworthy answers on new AI topics | Ask with citations |
| Anyone a week before the exam | A realistic mock test with a pass or fail | Official sample exam mode |

v1 is for one person on their own laptop. Multi-user use comes later.

## Success metrics

The v1 bar is that every official sample exam passes and CTFL search improves in story 7. Baselines are from 29 Dec 2026.

| Metric | How measured | Baseline | v1 target |
| --- | --- | --- | --- |
| Sample exam score | exam\_check on all 6 official exams | 75% to 97.5%, all pass | Every exam at or above 65%; CTFL average at or above 85% |
| Search recall@5 | QA’s 41 search questions | 56% overall, CTFL 45% | CTFL at or above 65%, overall at or above 70% |
| Grounded right answers | Right exam answers that also cite the expected section | Not measured yet | Measured in story 7; target set then |
| Bad generated questions | Generated quiz questions rejected by checks | Not measured yet | Reported every run; no bad question shown |
| Cost | response.usage per run | Full exam run $0.11 | Ask or one quiz question under $0.01 |

## Scope

**In scope for v1**

- Three syllabi: CTFL 4.0.1, CT-AI 2.0, CT-GenAI 1.1, with their official sample exams
- Three screens on a local web page: Ask, Practice quiz, Exam check
- The same features from the command line

**Out of scope for v1**

- Accounts, saved progress or score history
- Other ISTQB certifications
- Hosting it online
- Generated “Select TWO” questions, difficulty or K-levels
- Languages other than English

## Functional requirements

Priority: P0 = v1 cannot ship without it, P1 = should have.

**Ask**

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-1 | The student asks a question and can limit it to one syllabus. | P0 |
| FR-2 | The answer uses only the top 5 syllabus sections found by search, and is a few sentences long. | P0 |
| FR-3 | Every answer cites syllabus, version, section and page, e.g. “CTFL 4.0.1, 1.4.3, page 22”. Invented citations are dropped. | P0 |
| FR-4 | If the syllabi don’t answer the question, the app says so and gives no answer. Partial coverage is still answered. | P0 |
| FR-5 | An answer shows a short evidence quote from the cited section. | P1 |

**Practice quiz: new questions**

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-6 | The student picks a syllabus, optional chapter and number of questions (default 5). | P0 |
| FR-7 | Each question has 4 options and one correct answer, written from one syllabus section in the style of the real exam. | P0 |
| FR-8 | A question is shown only if its evidence quote appears word for word in the section and a second check answers it the same way. | P0 |
| FR-9 | After each answer the student sees right or wrong, the explanation, the evidence and the citation. A final score is shown. | P0 |
| FR-10 | The app reports how many questions were rejected and why. | P1 |

**Practice quiz: official sample exam**

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-11 | The student picks an official sample exam and answers its real questions, in order or shuffled. | P0 |
| FR-12 | “Select TWO” questions count only when both letters are right. | P0 |
| FR-13 | A final score shows PASS or FAIL at 65%, the official pass mark. | P0 |

**Exam check**

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-14 | Shows the study buddy’s own score on each official sample exam, from the last saved run. | P0 |
| FR-15 | Re-running the check is done from the command line only, because it costs money. | P0 |

## User flow

The page opens on three screens, and every path ends with something the student can check against the syllabus: a citation, an evidence quote or an official answer.

*Diagram: user flow (Open page → Ask / Practice quiz / Exam check). See the live version: https://claude.ai/artifact/6p6dotVnt4vKPCpTQ2BNXg*

Open the study buddy page\
Ask · Type a question and · pick a syllabus (optional) · Answer with citations, · or "not covered"\
Practice quiz · Choose new questions · or an official sample exam · Answer one question · See right or wrong, why, · evidence and citation · Final score · PASS or FAIL at 65% (exam)\
Exam check · Bot's score per exam, · from the last saved run · Re-run from the command · line (about \$0.11)\
next question

The dashed box is not on the page: re-running the exam check costs money, so it stays on the command line (FR-15).

## Screen design

One page with three tabs. The design is plain on purpose: the source of every answer (citation, evidence or official key) is always visible next to it.

*Wireframes of the three tabs. See the live version: https://claude.ai/artifact/6p6dotVnt4vKPCpTQ2BNXg*

Ask · Practice quiz · Exam check · What is a test oracle? · All syllabi ▾ · Ask · Answer in a few sentences, from the matching syllabus sections only. · CTFL 4.0.1, 1.4.3, page 22 · Source: ISTQB syllabi, © ISTQB (istqb.org)\
Ask · Practice quiz · Exam check · New questions · Official exam · CTFL ▾ · Chapter 4 ▾ · Count 5 ▾ · Start · Question 2 of 5 · Exam-style question written from one syllabus section · a) Option · b) Option (your pick) · c) Option · d) Option · Right · Why: one or two sentences · Evidence: quote from the section · CTFL 4.0.1, 4.2.1, page 42\
Ask · Practice quiz · Exam check · Exam · Right · Score · Result · CTFL exam A · 33/40 · 82.5% · PASS · CT-AI exam · 37/40 · 92.5% · PASS · … one row per sample exam · From the last saved run. Re-run from the command line (about \$0.11).

- **Ask:** the question box, an optional syllabus filter, the answer card with citation chips and the ISTQB credit line.
- **Practice quiz:** settings on one row, then one question at a time. Feedback appears beside the options only after the student answers, because the server grades (NFR-5). Official exam mode hides the chapter field and shows PASS or FAIL at the end.
- **Exam check:** a read-only table of the bot’s score per sample exam.

## Non-functional requirements

| ID | Area | Requirement |
| --- | --- | --- |
| NFR-1 | Grounding | Answers and questions come only from syllabus text, never general knowledge. Proven by citations, evidence quotes and checks in code. |
| NFR-2 | Copyright | ISTQB PDFs, syllabus text and exam questions are downloaded locally and never committed or published. The ISTQB credit line is shown with answers. |
| NFR-3 | Privacy and hosting | The server listens on 127.0.0.1 only. |
| NFR-4 | Security | The API key lives in a git-ignored .env file or a GitHub Secret, never in code or chat. |
| NFR-5 | Fair grading | The server grades quiz answers; correct answers never reach the browser before the student answers. |
| NFR-6 | Cost | Claude Haiku 5.5; every run that calls Claude prints its cost; one Ask or quiz question costs under $0.01. |
| NFR-7 | Speed | An answer or a quiz question appears in under 10 seconds. |
| NFR-8 | Quality gate | Free tests pass on every PR; paid tests against the real API pass on the CEO’s laptop before merge. |

## Risks and assumptions

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Claude mixes in general knowledge | Wrong or off-syllabus answers | Citations, evidence quote check, self-check on quiz questions |
| Exam scores overstate quality, because the sample exams are public and may be in the model’s training data | False confidence | Measure grounded right answers in story 7; CTFL exam D held out from the quiz generator |
| Search misses the right section (CTFL recall 45%) | “Not covered” or weak answers | Story 7 improves search, with before and after scores |
| ISTQB changes a syllabus or its download links | Ingest breaks or answers go stale | Versions recorded in sources.json and shown in every citation |
| Agent stories too large for 40 turns | Unfinished work, more rework | Split large stories (6a and 6b) and write edge cases into the story |

**Assumptions:** personal, non-commercial study use of the ISTQB material; the student has an Anthropic API key with a spending limit.

## Release plan

Six of nine stories are done; v1 ships after story 7. Each story is built by the Developer agent, reviewed by the QA agent, and merged by the CEO after the paid tests pass.

| Story | Delivers | Requirements | Status |
| --- | --- | --- | --- |
| 1. Download and chunk | Syllabus sections with page numbers | NFR-2 | Done |
| 2. Search | Top 5 sections per question, recall@5 | FR-2 | Done |
| 3. Answer with citations | Ask from the command line | FR-1 to FR-4 | Done |
| 4. Sample exams and scoring | Exam check | FR-14, FR-15 | Done |
| 5. Quiz generator | New practice questions | FR-6 to FR-10 | Done |
| 5b. Real exam practice | Official sample exam mode, exam-style questions | FR-11 to FR-13 | Done |
| 6a. Local web API | Server-side grading | NFR-3, NFR-5 | Next |
| 6b. Web page | The three screens | All P0 | Not started |
| 7. Better search | Before and after scores | Success metrics, FR-5 | Not started |

## Open questions

- [ ] Is the CTFL target of 85% average on the sample exams the right bar, or should it be higher?
- [ ] Does FR-5 (evidence quote on Ask answers) belong in story 7 or its own story?
- [ ] ISTQB copyright wording: check the notice inside the syllabus PDF and update the credit line if needed.
- [ ] After v1: is hosting it for other testers worth the licensing question?
