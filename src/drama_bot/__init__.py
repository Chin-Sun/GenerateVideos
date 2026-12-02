"""Feishu Chinese-dialogue drama MVP. No network calls on import.
Responsible for: naming the package and its version.
Not responsible for: any import side effects, network calls or configuration loading.
Key exports: __version__.
Design and failure semantics: importing the package must stay free of I/O so tools, tests and
the gates can import it anywhere.
"""

__version__ = "0.1.0"
