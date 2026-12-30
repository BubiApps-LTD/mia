# Set MIA up

Goal: set MIA up with the human, doing every step yourself. The human only opens MIA's own pages for passwords, keys and approvals. Never ask for a secret, password or key in the chat or a tool argument.

Method:

1. Call `setup_status`. Read again after each step: it names the current step and which tool or MIA page does it.
2. Ask the human: "Demo data or your own apps?" With no preference, take the demo.
3. Demo: call `setup_step(step="mode", mode="demo")`, then poll `setup_status` until the demo load is done. Call `projects_list`, then answer one everyday question with `sql_query` on days inside the demo window `setup_status` reports, with its provenance. Offer the questions in `state.starter_questions` (each names the token it needs). Tell the human where the demo's planted causes are written down, so they can check your answer: `setup_status` names that file in its demo_known_truths field.
4. Own apps: call `setup_step` with step `mode` and mode `connect`, then step `first_project`; add each app with `app_add` from the store link the human gives.
5. When `setup_status` names a human page, open it with the tool it names and tell the human what the page does. Do not ask for what that page collects.
6. Connect each source by the `connect_source` method. For code, connect GitHub, then `github_repos_list` and `project_repo_add`.
7. Before finishing, read `setup_status`: while its `agent_access` step is open, ask the human to click "Allow this agent" on the MIA page it names; without that your access ends with setup. Then call `setup_step` with step `complete`, then `sync_request` and `sync_status`, then follow the `first_question` method.
8. Say what is still missing. Ad changes stay proposals that the human approves on MIA's page.
