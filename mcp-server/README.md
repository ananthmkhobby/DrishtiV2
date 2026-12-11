# Drishti MCP server

Lets Claude set a child's homework, or a concept to learn, in Drishti. Forward the WhatsApp message or PDF
to Claude and say "add this to Drishti for Asha". Claude reads it, solves each question, and calls
`add_homework`. Or say "teach Asha adding fractions" and Claude calls `add_concept`.

## Tools
`list_children`, `add_child`, `add_homework`, `add_concept`, `list_homework`, `child_progress`, `link_tablet`

## Setup
```bash
pip install -r requirements.txt
```
Add to Claude Desktop (`claude_desktop_config.json`) or a project `.mcp.json`:
```json
{
  "mcpServers": {
    "drishti": {
      "command": "python",
      "args": ["/path/to/drishti/mcp-server/drishti_mcp.py"],
      "env": {
        "DRISHTI_URL": "http://localhost:8000/v1",
        "DRISHTI_EMAIL": "you@example.com",
        "DRISHTI_PASSWORD": "your-password"
      }
    }
  }
}
```
Create the guardian login once with `python scripts/set_password.py you@example.com "Your name"` in `backend/`.
Claude Code: `claude mcp add drishti -e DRISHTI_EMAIL=... -e DRISHTI_PASSWORD=... -- python /path/to/drishti_mcp.py`.
