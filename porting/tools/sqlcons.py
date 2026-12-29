"""Rewrite 17.0 `_sql_constraints = [(name, definition, message), ...]` into Odoo 20
`_name = models.Constraint(definition, message)` attributes (Odoo 20 ignores _sql_constraints)."""
import ast, sys, re

def convert(path):
    src = open(path).read()
    tree = ast.parse(src)
    lines = src.split('\n')
    edits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == '_sql_constraints' for t in node.targets):
            items = ast.literal_eval(node.value)
            indent = ' ' * node.col_offset
            new = []
            for name, definition, message in items:
                new.append(f"{indent}_{name} = models.Constraint(\n{indent}    {definition!r},\n{indent}    {message!r},\n{indent})")
            edits.append((node.lineno - 1, node.end_lineno, '\n'.join(new)))
    for start, end, text in sorted(edits, reverse=True):
        lines[start:end] = [text]
    open(path, 'w').write('\n'.join(lines))
    return len(edits)

if __name__ == '__main__':
    for p in sys.argv[1:]:
        print(p, convert(p))
