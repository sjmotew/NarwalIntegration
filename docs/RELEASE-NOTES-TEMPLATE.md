# Release notes template

Copy to `docs/RELEASE-NOTES-vX.Y.Z.md`, fill in, delete this line. The GitHub release body is the
same text with relative links made absolute. Write for someone deciding in five seconds whether to
upgrade, then give the evidence underneath.

```markdown
# vX.Y.Z — <three short clauses naming the headline changes>

On top of [vPREV](RELEASE-NOTES-vPREV.md). **<No breaking changes | One breaking change (what)>.**
<Minimum Home Assistant version, if it moved.> <N pull requests from M contributors, plus fixes of our own.>

## Who should upgrade

| Your robot | What changes for you |
|---|---|
| <model / product key> | <one line, user-visible: what broke or what you can now do> |
| All models | <one line> |

State plainly what is **not** fixed for a model, with the issue number.

---

## <User problem, phrased as the symptom, not the code path>

[#PR](url) closing [#issue](url) ([@reporter](url), [@author](url)).

<Two to four sentences: what you saw, why, what now happens. Name the firmware. Say what is
inferred and what is measured, and where confirmation was requested.>

<Repeat for each headline change: at most five sections.>

---

## Smaller fixes

- [#PR](url): **<bold the user-visible result>.** <One sentence of cause.> (<[#issue](url)>)

## Translations

<Language ([#PR](url), [@name](url))>

## Next

<vNEXT milestone link; the two or three issues it covers; anything pulled from this release and why.>

## Thanks

<PR authors first, then reporters and testers, each as [@name](url) with what they gave.>

<N> tests, CI green on the release commit, deployed to a live Home Assistant instance and verified on hardware before tagging.
```

## Rules

- **Lead with the verdict.** The title and the first paragraph say who needs this release.
- **Tell it by symptom.** "A docked Z10 Ultra no longer reads `idle`", not "dock field precedence".
- **One table per release for model splits.** Users search by model, not by PR number.
- **Never claim more than the evidence.** Mark inferred field meanings and unconfirmed fixes as such.
- **Every line has a number and a name.** PR or issue, plus the person who wrote or reported it.
- **Skip dependency and CI noise** unless it changes behaviour for a user.
- **CHANGELOG.md gets the short form** (one bullet per change, same wording as the bold lead); the
  long form lives here.
