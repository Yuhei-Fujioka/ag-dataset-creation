FROM mcr.microsoft.com/devcontainers/base:2-trixie

# Pre-create .gemini owned by vscode so Docker initializes the named volume
# with vscode:vscode ownership without needing sudo in postCreateCommand
# (which is disabled by --cap-drop=ALL and no-new-privileges:true).
RUN install -d -o vscode -g vscode /home/vscode/.gemini
