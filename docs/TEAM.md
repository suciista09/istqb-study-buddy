# The team

| Role | Who | Owns |
|---|---|---|
| CEO | Suci | Goal, budget, merges to main |
| CTO | Claude (mentor) | Architecture, agent instructions, guardrails, reviews |
| Product owner | Suci + Claude | User stories with acceptance criteria (GitHub issues) |
| Developer | Claude agent (`dev-agent.yml`, `.github/agents/developer.md`) | Code in `app/`, unit tests in `tests/unit/` |
| QA | Claude agent (`qa-agent.yml`, `.github/agents/qa.md`) | Acceptance tests in `tests/acceptance/`, the verdict |

## How a story flows

```
issue + label `ready`
  -> dev-agent: branch agent/issue-N, code + unit tests, opens PR
  -> qa-agent: acceptance tests, runs all tests, verdict
       approve        -> label qa-approved -> CEO reviews and merges
       changes, round 1 -> dev-agent round 2 -> qa-agent round 2
       changes, round 2 -> label needs-ceo, agents stop
```

## Guardrails (enforced by the workflows, not by trusting the agents)
- Developer cannot change `tests/acceptance/`, `.github/` or `CLAUDE.md`; QA can only change `tests/acceptance/`.
- Neither agent can commit, push, merge or approve: plain workflow steps do that.
- QA's "approve" is overruled if the workflow's own test run fails.
- At most 2 rounds per story, 40 turns and 30 minutes per agent run.
- Both run on Haiku; the cost of each run is posted on the PR.

## Known limit
GitHub does not start workflows for events made with `GITHUB_TOKEN`, so the agents hand over with `gh workflow run` (the one exception), and `ci.yml` does not run on agent PRs. The QA workflow runs the tests instead.
