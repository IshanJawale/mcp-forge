# AgentOS

Small local models that learn unseen applications from their documentation and build their own MCP tools.

The end result is a web frontend: **Launch App** starts the test application in an isolated Docker
environment, **Launch Agent** starts our agent and harness in a second isolated environment, then you
give it an objective and watch it research, build, test and repair its own MCP tool live, followed by
the hidden verifier's verdict and the experiment results (PLAN.md §17).

- [PLAN.md](PLAN.md): architecture, experiments, roadmap
- [AGENT.md](AGENT.md): runtime agent specifications
- [CLAUDE.md](CLAUDE.md): contributor / coding-assistant guide
- [TEAM.md](TEAM.md): who builds what (Ishan / Soham), milestones, working rules
- [simapp/README.md](simapp/README.md): ShopSim, the simulated application the agents work on
