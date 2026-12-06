# Third-party notices

## Tasshack dreame-vacuum

Source: https://github.com/Tasshack/dreame-vacuum (tag v2.0.3).

The following files are derived from `custom_components/dreame_vacuum/dreame/types.py` of that project:

- `docs/TABLES.md`
- `mova_local/tables.py`

The name tables at the end of `mova_local/tables.py` (value to key, warning codes, vacuum states) are also
derived from `custom_components/dreame_vacuum/dreame/const.py`, `custom_components/dreame_vacuum/dreame/types.py`
and `custom_components/dreame_vacuum/vacuum.py` of the same project (docs/ENTITIES.md E4).

`mova_local/guard.py` takes protocol facts only, no code, from `custom_components/dreame_vacuum/dreame/device.py`
of the same project: the top-level keys of a map edit (rule R13) and the shape of the map-restore value (R15).

`mova_local/mapimg.py` takes its room type names from
`custom_components/dreame_vacuum/dreame/types.py`, and its pixel layouts, room boxes and room
names from `custom_components/dreame_vacuum/dreame/map.py` of the same project.

Licence text (verbatim):

```
MIT License

Copyright (c) 2022 Tasshack

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
