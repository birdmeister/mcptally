# Security

## What counts

mcptally promises that it never exports arguments, results, error messages, IP addresses,
user agents or session ids. **Anything that makes it export more than that is a security
issue**, even if nothing is "hacked": a leaked search term is a leak.

Report it too if you find a way to make the collector config or the exporter pass an
attribute that is not on the allowlist (see "What is exported" in the README).

## How to report

Use GitHub's private vulnerability reporting: the **Security** tab of this repository,
then **Report a vulnerability**. Please do not open a public issue for a leak.

You get an answer within a week. Fixes go out as a patch release of the latest version;
older versions are not patched.
