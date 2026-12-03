# Stuck review diagnostics

A pull request whose review keeps failing without posting a verdict is stopped
after three review errors, and the worker files one tracking issue for it in the
code repository, titled `Review stuck: PR #<n>`. Only a posted review resets
the count; a change of head does not. A classified diagnostic is evidence for a
human, not a reason to grant another attempt.

## What the worker reports

The worker reads a bounded 128 KiB tail of the review log and prefers a specific
error over a later generic "command failed" or cleanup line. Both the worker's
failure report and its retained JSON use that diagnostic. Issues publish fixed
descriptions only; raw log text, paths, and credentials remain local. The
specific public descriptions include GitHub rate limits and permissions,
unavailable reviewer models, argument-size limits, exhausted disk space, and
timeouts.

An issue that says only `review command failed` may be upgraded to an actual
diagnosis by a later report. Equally informative reports from other workers do
not overwrite one another. No failure counter or retry policy changes as a
result of classification.

A reviewer provider that is unusable (a revoked credential, an exhausted
subscription window) is not counted against any pull request: the engine exits
with status 3 having posted nothing, and the loop backs off.

## Reading a report

Do not infer a rubric contradiction from an exit status of 1. Diagnostics that
were never published cannot be reconstructed from the issue. A further
end-to-end reproduction should be one explicitly targeted scratch run of the
engine with a fresh store and no `--post`; do not repeatedly reset the failing
worker's counter.

## Provenance

This behaviour is the upstream worker's, introduced there after an investigation
of three unexplained review failures on one pull request (2026-09-17). The
investigation notes concerned that project's repositories and are not reproduced
here. No Procyon review has failed this way, because no Procyon review has been
run by this worker yet.
