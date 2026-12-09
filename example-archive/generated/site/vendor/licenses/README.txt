Third-party files in this folder, each with its licence. Everything else in
vendor/ is part of Plaintext Family History (MIT).

d3.min.js: D3 7.9.0, ISC, see d3-ISC.txt
d3-flextree.js: d3-flextree 2.1.2, WTFPL v2, see d3-flextree-WTFPL.txt
topojson-client.min.js: topojson-client 3.1.0, ISC, see topojson-client-ISC.txt
fha-world.js: world-atlas 2.0.2 countries-110m (Natural Earth, public domain), ISC, see world-atlas-ISC.txt
                The family map draws it in the browser; the drawn map on list pages (tools/site.py `_drawn_map`)
                reads its land outline at build time. Nothing is fetched.

fha-save-chart.js is our own code. Its way of copying styles onto a saved chart
is adapted from the idea in topola-viewer (Apache License 2.0); no code was copied.
