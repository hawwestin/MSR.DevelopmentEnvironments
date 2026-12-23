# Cline with LiteLLM

The Compose stack exposes LiteLLM on `127.0.0.1:4000` and loads
[`config_slim.yml`](lm_configs/config_slim.yml).

1. Install the Cline VS Code extension and open its settings.
2. Select **LiteLLM** as the API provider and set the base URL to
   `http://localhost:4000`. If VS Code runs in a different environment, use an
   address reachable from the extension; the default Compose port is bound to
   loopback only.
3. Enter a LiteLLM API key in Cline's credential field. Prefer a restricted
   virtual key over the master key; never put the key in this file.
4. Select `local-agent`, the configured tool-calling model, or another
   compatible alias exposed by the proxy. The slim config also provides
   `local-coding`, `local-general`, `local-autocomplete`, and
   `local-nomic-embed-text`; model capabilities differ.
5. Test a simple request in Cline's plan mode. Ensure the corresponding Ollama
   model has been installed before using it.

See [Cline's LiteLLM configuration guide](https://docs.cline.bot/enterprise-solutions/configuration/remote-configuration/litellm/member-configuration)
for provider settings.

# official vs code extension from liteLLm
https://docs.litellm.ai/docs/tutorials/github_copilot_integration 

## Step 1: Build and install the extension
NPM install on windows
```powershell
winget install OpenJS.NodeJS.LTS
```


```powershell
git clone https://github.com/BerriAI/litellm.git
cd litellm/vscode-extension
npm ci
npm run package
code --install-extension litellm-vscode-0.1.0.vsix
```
## Step 2: Connect to your gateway

   1.  Run `Chat: Manage Language Models` from the Command Palette and pick LiteLLM
   2.  Enter a name for the connection, the gateway URL (for example https://litellm.example.com), and a LiteLLM API key: a virtual key, or on an SSO gateway the output of lite auth print-token (see the next section). The key is stored in VS Code's secret storage

The Language Models editor now lists the chat models that key can reach under the name you chose. Add LiteLLM again with another name to reach a second gateway or a second key.