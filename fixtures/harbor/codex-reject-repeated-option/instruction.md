# Reject repeated options

Add `reject_repeated=False` to `click.Option`. When true, reject a second command-line occurrence of that same option with a Click usage error, including when occurrences use different aliases or opposite boolean flag forms. Apply this to value options, flags, count and multiple options. Defaults and environment values are not command-line occurrences. Different options do not conflict. With the default setting preserve existing behavior. Implement in both `click.core` and `click.parser`. Codex-assisted task.
