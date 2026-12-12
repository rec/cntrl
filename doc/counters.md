# Step through controller values

This switch changes volume in steps of five. At either limit the direction reverses.

```toml
[counters.volume]
type = 'control-change'
output = 'din'
channel = 1
controller = 7
initial = 90
minimum = 60
maximum = 110
step = 5
boundary = 'bounce'

[switches.volume]
button = 'A'
on = {operation = 'scroll-counter', counter = 'volume'}
```

Omit `boundary` to wrap to the other end. Use `direction = 'backward'` in the action to step the other way.
