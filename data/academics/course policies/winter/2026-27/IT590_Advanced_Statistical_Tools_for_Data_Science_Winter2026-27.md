---
title: "IT590 Advanced Statistical Tools for Data Science Winter 2026-27"
url: "https://ecampus.daiict.ac.in/webapp/intranet/index.jsp"
category: "Academics - Course Policies"
scraped_by: "Codex"
scraped_date: "2026-12-19"
team: "Squad D"
source_type: "PDF"
pdf_name: "IT590_AdvancedStatisticalToolsForDataScience_Winter27 - Ved Piyush.pdf"
course_code: "IT590"
faculty_name: ["Ved Piyush"]
semester: "Winter 2026-27"
academic_year: "2026-27"
is_latest: true
authorization: ["faculty", "student"]
---

# IT590: Advanced Statistical Tools for Data Science

## Course Overview
| Field | Details |
|---|---|
| **Course Code** | IT590 |
| **Course Name** | Advanced Statistical Tools for Data Science |
| **Instructor(s)** | Ved Piyush |
| **Slot** | 6 |
| **Credits** | 3-1-0-4 |
| **Semester Offered** | Winter 2026-27 |
| **Type** | Elective |
| **Program(s)** | B.Tech ICT, ICT-CS, MnC and MSc DS |
| **Year / Semester in Program** | VI/VIII and II respectively |
| **Associated Lab** | Not stated in source document. |
| **Prerequisites** | Probability, statistics and linear algebra |
| **Foundation For** | Not stated in source document. |

## Course Description
A note from your instructor Data science jobs are full of questions that sound simple and are easy to get wrong. Did the new feature actually increase sales, or is it just noise? Is the new model really better than the old one? How sure are we about this number before it goes to leadership? What do we do when a third of the data is missing?

This course is about answering questions like these properly. It is hands-on: we work with real datasets and write Python every week, and you finish with a project you can talk about in internship and job interviews.

The course is built around problems that come up again and again in industry, not textbook exercises.

Who this course is for You should have taken one course in probability and statistics: SC224 Probability and Statistics (ICT), MC216 Probability and Random Processes with MC221 Mathematical Statistics (MnC), or DS602 Statistical Methods (M.Sc. Data Science). You should also have done linear algebra: SC223 Linear Algebra, MC215 Linear Algebra or DS601 Mathematical Foundation for Data Science.

Some Python helps, but you don't need to be an expert. The first two tutorials get everyone up to speed.

You don't need a machine learning course, though one (IE406 Machine Learning, MC321 Machine Learning or DS605 Fundamentals of Machine Learning) won't hurt.

## Course Outcomes (COs)
Course outcomes

After this course, students will be able to:

| CO# | Description |
|---|---|
| 1 | Apply regression, resampling, conformal, experimental, Bayesian, missing-data and survival methods to estimate effects, quantify uncertainty and make predictions from data. |
| 2 | Design and analyze experiments, and evaluate machine learning models and AI systems with valid statistical comparisons. |
| 3 | Implement these methods in Python on real datasets and communicate conclusions together with their uncertainty. |

## Program Outcome Mapping (PO Mapping)
Programme outcomes addressed Outcome Description

PO1 Engineering knowledge: Apply the knowledge of mathematics, science, engineering fundamentals, and an engineering specialization to the solution of complex engineering problems.

PO2 Problem analysis: Identify, formulate, review research literature, and analyze complex engineering problems reaching substantiated conclusions using first principles of mathematics, natural sciences, and engineering sciences.

PO4 Conduct investigations of complex problems: Use research-based knowledge and research methods including design of experiments, analysis and interpretation of data, and synthesis of the information to provide valid conclusions.

PO5 Modern tool usage: Create, select, and apply appropriate techniques, resources, and modern engineering and IT tools including prediction and modeling to complex engineering activities with an understanding of the limitations.

## Course Structure
What you'll learn Six modules and a set of case studies, 39 lectures in all, planned around the Winter 2026-27 academic calendar.

Topics, their order and lecture counts may change slightly during the semester.

1 Regression, done properly — 7 lectures Regression is the workhorse of data science. You will learn to read regression output correctly, get the standard errors right when the same user shows up many times, model clicks, orders and yes/no outcomes, and choose between models without overfitting.

You'll be able to answer questions like: “Which factors actually drive churn, and by how much?” “Lasso dropped my favorite feature. Does that mean it doesn't matter?”

2 How sure are you? — 5 lectures Every number on a dashboard comes with uncertainty. You will learn to put error bars on any metric, check whether a model's probabilities can be trusted, and give a range around any prediction instead of a single number.

You'll be able to answer questions like: “Give me a range for next month's demand, not just one number.” “The model says 80%. Is it right 80% of the time?”

3 Is the new model actually better? — 5 lectures How to test models without fooling yourself, compare two models fairly, and evaluate chatbots and LLM features when even human raters disagree.

You'll be able to answer questions like: “Model B scores 2 points higher. Do we ship it?” “Offline results looked great, but production tanked. Why?”

4 A/B testing — 7 lectures How tech companies decide whether a new feature, price or design actually worked: planning a test, knowing when it is done, and avoiding the mistakes that lead teams to ship changes that do nothing.

You'll be able to answer questions like: “How long should we run this test?” “We checked every day and stopped once p dropped below 0.05. Is that a problem?”

5 Bayesian thinking — 8 lectures A different way to reason with data, and the right one when data is thin: thousands of stores with a few sales each, products with three reviews, or a test you would like to stop early. Includes hands-on modeling in PyMC.

You'll be able to answer questions like: “How do we rank restaurants when some have 3 reviews and some have 3,000?” “What is the chance that version B is better than A?”

6 Messy data — 5 lectures You will learn what to do about missing values, how to measure churn when most customers haven't left yet, and how to find training labels that are simply wrong.

You'll be able to answer questions like: “30% of the income column is missing. What now?” “How long do customers stay, if most of them haven't left yet?”

+ Case studies — 2 lectures We finish by working through complete problems from start to finish, the way you would at a job: a messy dataset, a real question, and a decision you can defend. They double as practice for interview case questions.

The semester Dates are from DAU's Winter 2026-27 academic calendar, which is still marked tentative.

Month — Topics — Milestones

January — Module 1 (regression); start of Module 2 — Classes begin Monday 4 January;

(uncertainty) — form project groups

February — Rest of Module 2; Module 3 (evaluating — Project proposal due models); start of Module 4 (A/B testing)

March — Rest of Module 4; start of Module 5 (Bayesian — In-semester exam, 13 to 17 March;

thinking) — in-semester break, 22 to 26 March

April — Rest of Module 5; Module 6 (messy data); case — Project presentations in the last two

studies — weeks; last class Friday 30 April

May — End-semester exam, 3 to 11 May

## Weekly Schedule / Lecture Plan
Appendix I: Detailed course content Topics, their order and lecture counts may change slightly during the semester.

Unit — Content — Lectures

Module 1: Regression, done properly 7 lectures Explanation versus prediction; least squares; interpreting coefficients, 1A Regression as the

interactions and transformations; checking a fit for outliers and unequal — 2 workhorse spread.

1B Standard errors you can — Robust and clustered standard errors; why repeated observations on the — 1

trust — same user are not independent.

Logistic regression and odds ratios; Poisson and negative binomial 1C Yes/no outcomes, counts

regression for counts; the Bradley-Terry model for ranking from head-to- — 2 and rankings head results.

Training versus test error; AIC, BIC and cross-validation; ridge and lasso;

1D Choosing a model — 2 why lasso may drop a feature that still matters.

Unit — Content — Lectures

Module 2: How sure are you? 5 lectures Standard errors and confidence intervals for any number (medians,

2A The bootstrap — ratios, AUC) by resampling; resampling users rather than rows; when it — 2 fails.

Do predicted probabilities match what happens? Reliability plots and

2B Calibration — 1 simple ways to fix miscalibrated probabilities.

2C Prediction intervals for — Conformal prediction: intervals and prediction sets around any model — 2

any model — with a coverage guarantee, and when it breaks.

Module 3: Is the new model actually better? 5 lectures

3A Testing models without — What cross-validation estimates; data leakage; splitting by user and by — 2

fooling yourself — time; tuning without overfitting the test set.

Paired comparisons on the same test set; how many test examples you

3B Comparing two models — 1 need.

Error bars for benchmark scores; agreement between human raters 3C Benchmarks, raters and

(Cohen's kappa); using one model to grade another, with LLM — 1 judges evaluations as the example. 3D Spotting when data

Two-sample and permutation tests for detecting drift in incoming data. — 1 changes

Module 4: A/B testing 7 lectures Correlation versus causation; potential outcomes; the average treatment

4A Why randomize — 1 effect; why randomization works.

Choosing metrics; what to randomize; power, smallest effect worth

4B Planning a test — 2 detecting, and sample size.

Comparing groups with a regression; metrics that are ratios, such as

4C Analyzing a test — 2 click-through rate; checking that the traffic split worked; novelty effects.

4D Getting answers faster, — Using pre-experiment data to reduce noise; why checking results every — 1

safely — day inflates false positives.

False discoveries when testing many things; the Benjamini-Hochberg

4E Many metrics at once — 1 procedure.

Module 5: Bayesian thinking 8 lectures

5A Bayesian thinking and — Prior, likelihood and posterior with the Beta-Binomial model; credible — 2

Bayesian A/B testing — intervals; the probability that B beats A.

5B Bayesian regression in — Fitting regression models in PyMC; what MCMC does at a high level; — 2

PyMC — checking that the fit worked.

Partial pooling for many small groups; varying intercepts and slopes;

5C Hierarchical models — 3 smoothing click-through rates and ranking items with few ratings.

Exploration versus exploitation; Thompson sampling; when to use a

5D Bandits — 1 bandit instead of an A/B test.

Module 6: Messy data 5 lectures

6A Why missing data — Missing completely at random, at random and not at random; why — 1

matters — dropping rows can mislead.

Unit — Content — Lectures Simple versus multiple imputation; missingness indicators; imputing

6B Filling in missing values — 1 inside an ML pipeline to avoid leakage.

6C Churn and time-to-event — Censoring; survival curves; comparing groups; Cox regression for what — 2

data — drives churn.

6D Wrong labels — Finding mislabeled training data; annotator disagreement. — 1 Complete problems on real data that draw on several modules, also

Case studies — 2 practiced as interview case questions.

Total — 39

## Evaluation / Grading Scheme
| Component | Weightage |
|---|---|
| In-class tutorials (best 10 of about 12) | 10% |
| Project (groups of 2 or 3, real dataset) | 20% |
| In-semester exam (13–17 March) | 30% |
| End-semester exam (3–11 May) | 40% |
| **Total** | **100%** |

The project. Pick a real dataset and a question you care about. Submit a one-page proposal in February and present in late April. Your analysis has to say how sure you are of the result and test your model on data it hasn't seen. 10 of the 20 marks come from your own answers in the Q&A, so everyone in the group needs to understand the whole project.

The rules. There are no make-ups for tutorial exercises, the in-semester exam or the project, and late project work isn't accepted. If you miss the end-semester exam for a genuine reason, the Incomplete (I) grade process in the academic regulations applies. AI tools are fine in the project if you say how you used them, but not in tutorials or exams. Grading is relative, with a minimum expected standard.

## Textbooks and References
What to read You don't need to buy anything. Lecture notes and Python notebooks cover everything you need; the readings below are free online and are there for support.

Main books

- An Introduction to Statistical Learning with Applications in Python by James, Witten, Hastie, Tibshirani and Taylor (Springer, 2023). Used in most modules.

- Think Bayes, 2nd edition by Allen B. Downey. Free online with Python notebooks. Used in Module 5.

Short reads

- How Not To Run an A/B Test by Evan Miller (Module 4).

- A Gentle Introduction to Conformal Prediction by Angelopoulos and Bates, arXiv:2107.07511 (Module 2).

- Adding Error Bars to Evals by Evan Miller, arXiv:2411.00640 (Module 3).

If you want to go further

- Regression and Other Stories by Gelman, Hill and Vehtari (Cambridge University Press, 2020).

- Bayes Rules! by Johnson, Ott and Dogucu (CRC Press).

- Causal Inference for the Brave and True by Matheus Facure Alves.

- Flexible Imputation of Missing Data by Stef van Buuren (2nd edition).

## Program Structure Context
Category Elective Open to B.Tech ICT and ICT-CS (Technical Elective, Sem VI/VIII), B.Tech MnC (MnC Elective, Sem VI/VIII), M.Sc. Data Science (Technical Elective, Sem II)

## Additional Notes
- **Policy status:** Latest course policy in the Winter 2026-27 collection.

Instructor Ved Piyush, ved_piyush@dau.ac.in Office hours Tuesday 10:00 to 11:00 am and Friday 3:00 to 4:00 pm. These are placeholders; the exact times and room will be shared once the Winter timetable is out.

## Downloads and Resources
| Resource | Type | Link |
|---|---|---|
| IT590_AdvancedStatisticalToolsForDataScience_Winter27 - Ved Piyush.pdf | PDF | [Download IT590_AdvancedStatisticalToolsForDataScience_Winter27 - Ved Piyush.pdf](https://ecampus.daiict.ac.in/webapp/intranet/index.jsp) |

## Document Metadata
| Field | Value |
|---|---|
| **Source PDF** | IT590_AdvancedStatisticalToolsForDataScience_Winter27 - Ved Piyush.pdf |
| **Teaching assignment sources** | Slots_Win_2026-27_v4 (1).xlsx and Shortname of faculties.xlsx |
| **Scraped Date** | 2026-12-19 |
| **Intranet Portal** | [DA-IICT Intranet](https://ecampus.daiict.ac.in/webapp/intranet/index.jsp) |
| **Academic Guidelines** | [DAU Academics](https://daiict.ac.in/academics) |
