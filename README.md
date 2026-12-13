# autoresearch

A lab of AI research agents that lives on the login node of a supercomputer (NERSC
Perlmutter first). A postdoc agent and several student agents plan and run experiments as
Slurm jobs; a plain program, the lab manager, enforces budgets and approval gates; and the
professor approves anything large, anything that changes how results are judged, and any
change of direction. It is built on Lambda's
[the_lab.api](https://github.com/LambdaLabsML/the_lab.api).

**Status:** under construction. See `docs/` (published to GitHub Pages) for the design,
`docs/notes/decisions/log.md` for why each choice was made, and `CLAUDE.md` for the rules
every contributor follows.

## Development

```bash
source scripts/dev_env.sh   # keeps the environment and caches on $SCRATCH
uv sync                     # creates the environment
uv run pre-commit install   # ruff and hygiene checks at every commit
uv run pytest               # tests
```
