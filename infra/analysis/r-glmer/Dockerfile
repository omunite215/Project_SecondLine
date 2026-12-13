# KG-19 S5 / Q1: the registered H1 fit, lme4::glmer(nAGQ = 10), in a pinned R container.
# Pins: the base image by digest (R 4.5.2), and CRAN packages through the image's dated P3M snapshot
# (CRAN=https://p3m.dev/cran/__linux__/noble/2026-03-10), so `lme4` and its deps resolve to fixed versions.
# The built image's digest goes into the KG-16 freeze (FREEZE.json), next to the analysis-code commit.
# linux/amd64 because P3M serves prebuilt binaries for it; on Apple silicon Docker runs it under emulation.
FROM --platform=linux/amd64 rocker/r-ver@sha256:fd4ccdd3a4a6f7ef805e2daeee2a0fe3bf126bc231f36351223baecf5a595a4c

RUN install2.r --error --skipinstalled lme4 \
 && Rscript -e 'cat("lme4", as.character(packageVersion("lme4")), "\n")'

COPY h1_glmer.R /opt/kg19/h1_glmer.R
ENTRYPOINT ["Rscript", "/opt/kg19/h1_glmer.R"]
