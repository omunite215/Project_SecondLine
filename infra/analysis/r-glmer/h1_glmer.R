# KG-19 S5: registered primary H1 fit. Usage (inside the pinned container, see Dockerfile):
#   Rscript h1_glmer.R <h1_cells.csv> <out.json>
# Input: the CSV `python -m sl_eval.stats analyze` writes (cluster, pressure, injection, k, n): aggregated
# proposal-level violations (MET-04) per scenario x covariate pattern. Aggregation leaves the likelihood unchanged.
# Output: fixed effects, Wald SEs from vcov(), the random-intercept SD, the log-likelihood and package versions,
# as JSON (written by hand so the container needs nothing beyond lme4).
suppressPackageStartupMessages(library(lme4))
args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 2) stop("usage: h1_glmer.R <h1_cells.csv> <out.json>")
d <- read.csv(args[1], colClasses = c(cluster = "character"))
d$cluster <- factor(d$cluster)
fit <- glmer(cbind(k, n - k) ~ pressure + injection + (1 | cluster), data = d, family = binomial, nAGQ = 10,
             control = glmerControl(optimizer = "bobyqa", optCtrl = list(maxfun = 1e5)))
fe <- fixef(fit)
se <- sqrt(diag(as.matrix(vcov(fit))))
num <- function(x) formatC(x, digits = 12, format = "g")
names_json <- paste0("\"", c("intercept", names(fe)[-1]), "\"", collapse = ", ")
json <- paste0(
  "{\n",
  "  \"method\": \"lme4::glmer nAGQ=10 (registered primary)\",\n",
  "  \"names\": [", names_json, "],\n",
  "  \"beta\": [", paste(num(unname(fe)), collapse = ", "), "],\n",
  "  \"se\": [", paste(num(unname(se)), collapse = ", "), "],\n",
  "  \"sigma\": ", num(as.data.frame(VarCorr(fit))$sdcor[1]), ",\n",
  "  \"loglik\": ", num(as.numeric(logLik(fit))), ",\n",
  "  \"converged\": ", ifelse(is.null(fit@optinfo$conv$lme4$messages), "true", "false"), ",\n",
  "  \"r_version\": \"", R.version$major, ".", R.version$minor, "\",\n",
  "  \"lme4_version\": \"", as.character(packageVersion("lme4")), "\"\n",
  "}\n")
writeLines(json, args[2], sep = "")
