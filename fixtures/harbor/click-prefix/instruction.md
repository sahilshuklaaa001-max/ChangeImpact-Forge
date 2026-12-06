# Optional output prefix

Add an optional `prefix` keyword argument to both `click.echo` and
`click.secho`. When supplied, write the prefix immediately before the message,
without changing the existing newline, file, error-stream, or color behavior.
The prefix is plain text and is not affected by `secho` styling. For byte
messages, encode the prefix as UTF-8 and write it to the same binary stream.
An omitted prefix must preserve the existing behavior. Implement this in both
`src/click/utils.py` and `src/click/termui.py`.
