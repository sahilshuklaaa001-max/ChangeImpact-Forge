# Optional visible-width line padding

Add the optional keyword `pad_lines=False` to `click.formatting.wrap_text`. When true, pad each wrapped output line on the right with spaces until its visible width is `width`; ANSI style sequences must not count toward visible width. Existing indentation counts toward width. Preserve existing behavior when omitted or false. Implement the wrapping behavior in `click._textwrap.TextWrapper` and pass the option from `click.formatting.wrap_text`. Empty input must stay empty. Paragraph separators remain blank. This task was authored with Codex assistance.
