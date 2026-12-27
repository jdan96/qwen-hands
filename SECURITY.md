# Security

qwen-hands gives an AI model your real mouse and keyboard, so please report anything that weakens its limits:

- the AI acting after you stopped it, or while the stop watcher isn't running
- a `run_code` program getting out of its sandbox: reading your files, using the network, or acting without the server
- text on the screen (a window title, a button name) that ends up looking like an instruction from qwen-hands

Report it privately under **Security > Report a vulnerability** on GitHub. I'll answer there.

An AI model that does something unwise while it is allowed to act is not a bug in qwen-hands. Watch it, and press Esc twice to stop it.
