The typefaces in design/fonts/, each with its licence. Both are under the
SIL Open Font License 1.1, which lets them travel with every site the archive
builds. Each face is split into a latin and a latin-ext file with the same
unicode ranges, so a page loads the second only when a name needs it.

playfair-display-var-*.woff2 (upright) and playfair-display-var-i-*.woff2
(italic): Playfair Display, variable weight 400 to 900, the latin and
latin-ext files of @fontsource-variable/playfair-display 5.3.0, unchanged.
SIL OFL 1.1, see OFL-PlayfairDisplay.txt.

lato-400-*.woff2, lato-400i-*.woff2, lato-700-*.woff2: Lato 2.015 regular,
italic and bold, from the lato-font 3.0.0 package (the official Lato 2 web
files), cut to the two ranges with fontTools' subsetter. Lato 2 has the
Central and Eastern European letters (č ř ő ş ă ł) that the older Lato on
Google Fonts lacks. SIL OFL 1.1, see OFL-Lato.txt.
