# Answer Sheet Evaluation Pilot — Design

Date: 2026-12-29
Status: draft, awaiting approval
Related: `2026-12-29-cbse-tutor-design.md`

This is a **separate agent**, not part of @CBSETutor (owner, 2026-12-29).

## Intent

Find out, on Gradex's own students' papers, whether AI can suggest marks for
handwritten answers accurately enough to save teachers time. The result is a
go or no-go decision and a choice of model, not a product.

## Goals

- Measure, per question, how closely AI marks agree with teacher marks.
- Compare Qwen3.7-Flash, Claude Haiku 5.5 and Claude Sonnet 5.6.
- Measure cost per sheet and teacher checking time.

## Non-goals

- Any marks reaching the LMS, a student or a parent.
- Integration with Raven, the LMS, Disha or @CBSETutor.
- More than one subject.

## Anti-goals

- A model is chosen on price before its accuracy is known.
- Student names or faces are sent to an AI provider.

## Approaches

| | What | Trade-off |
|---|---|---|
| **A** | Offline script over scans of already-marked sheets | Quick, no risk to students; says little about review time unless teachers also try reviewing |
| B | Build review screen in the LMS first | Real workflow data; much work before knowing if marking is any good |
| C | Teachers paste photos into a chat assistant | No build; no consistent or measurable results |

**A, with a small timed review at the end.** Recommended by the author.

## Design

**Sample.** 100 answer sheets (or all there are of one test if fewer) in one
subject, already marked by teachers, from Class 10. Start with Science or Maths
where marking schemes are firm. Record the mix of handwriting quality and
language.

**Second teacher.** 20 of the sheets are re-marked blind by another teacher.
Teacher-to-teacher agreement is the yardstick.

**Preparation.** Scan with a document scanner (300 dpi). Cover or crop name,
phone and roll number; identify sheets by a random code. The code-to-student
list stays offline. Written consent from parents first.

**Input per sheet.** Page images, question paper, marking scheme with marks per
step.

**Output per question.** Marks, the scheme points found or missed, the text it
relied on, and an `unreadable` flag. No answer may be given marks without a
quoted basis.

**Runs.** Each model marks every sheet in one request per sheet. Sonnet is also
run twice on 20 sheets to measure how much it varies against itself.

**Script.** Lives outside this repo (proposed: `~/projects/gradex-content/tools/
answer-eval/`). Data and results stay on the owner's machine.

## Measures and pass mark

Proposed; the owner sets them before the first run.

| Measure | Pass |
|---|---|
| Questions within 1 mark of the teacher | at least 95% |
| Sheet total within 3% of the teacher | at least 90% of sheets |
| Consistent over- or under-marking | under 1% of total marks |
| Agreement compared with teacher-to-teacher | not clearly worse |
| Teacher time to check 10 sheets vs. mark 10 fresh | at least 30% less |

Also report separately: long answers, numericals, diagrams, and Hindi or
Hinglish answers. A model may pass for some question types only.

**Decision.** The cheapest model that passes. If none passes, stop.

## Cost

About $20 to $40 of AI use for 100 sheets across the three models with repeats,
estimated at 12 pages a sheet (list prices 2026-12-29). The larger cost is
scanning about 1,200 pages and teacher time.

## Risks

- Misread digits, signs, powers; crossed-out or continued answers; wrong
  question numbers; weak on diagrams and maps.
- Qwen means a second provider holding minors' work. Check its data retention
  and storage location before sending anything; skip it if unacceptable.

## If it passes

A separate design for the evaluation agent. It would suggest marks on the tests
marks screen: teacher confirms each, then admin approval as now.

## Needed from the owner

- Subject, the marked sheets, question paper and marking scheme.
- Parent consent, and a teacher for the blind re-marking.
- API access for both providers.

## Left to the builder

Script language, prompts, result format.
