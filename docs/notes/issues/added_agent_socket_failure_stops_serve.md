---
kind: issue
area: proxy
status: open
opened: 2026-12-13
---

# A replaced student's socket that cannot be bound stops the whole lab manager

Found by the WP9c review (`research/2026-12-13_review_wp9c_control.md`, L3). `serve_proxy` treats
every agent's server alike: when one ends with an error, `serve_proxy` raises, and `serve`
shuts down. For the agents of the cold start that is the intended rule (a proxy that cannot
serve every agent should not start). For a student added by `replace` (`Proxy.add_agent`), a
setup failure of its socket (a folder of the wrong mode, a bind error) also ends `serve_proxy`,
so one failed `replace` takes every agent's proxy socket and the lab manager down
(`tests/proxy/test_proxy_serve.py::TestAddAgent::test_a_socket_folder_that_cannot_be_made_fails_the_waiting_call_and_the_proxy_stops`
asserts this). The successor also stays registered in the proxy, so `add_agent` cannot be
retried in the same `serve`.

Option: for an added agent, a failure before its socket is bound fails only the waiting
`add_agent` call (the `replace` command answers `ok: false`), removes the agent from the
proxy's maps, and leaves the others served; the next cold start gives it its socket.
