---
title: "IE402 Optimization Winter 2026-27"
url: "https://ecampus.daiict.ac.in/webapp/intranet/index.jsp"
category: "Academics - Course Policies"
scraped_by: "Codex"
scraped_date: "2026-12-19"
team: "Squad D"
source_type: "PDF"
pdf_name: "IE402_Optimization_Winter27 - Kuntal Som.pdf"
course_code: "IE402"
faculty_name: ["Kuntal Som"]
semester: "Winter 2026-27"
academic_year: "2026-27"
is_latest: true
authorization: ["faculty", "student"]
---

# IE402: Optimization

## Course Overview
| Field | Details |
|---|---|
| **Course Code** | IE402 |
| **Course Name** | Optimization |
| **Instructor(s)** | Kuntal Som |
| **Slot** | 8 |
| **Credits** | 3-0-2-4 |
| **Semester Offered** | Winter 2026-27 |
| **Type** | Elective |
| **Program(s)** | B.Tech |
| **Year / Semester in Program** | Not stated in source document. |
| **Associated Lab** | 2 practical hours/week |
| **Prerequisites** | Multivariable calculus, linear algebra, matrix theory and basic programming |
| **Foundation For** | Not stated in source document. |

## Course Description
This course introduces the theory, algorithms and applications of optimization for engineering and management problems. Students learn to formulate real-world decision problems as mathematical models and solve them both analytically and computationally.

The course covers optimality conditions for unconstrained and constrained problems (including Fermat’s rule and KKT conditions), numerical methods (gradient, stochastic gradient, Newton, conjugate gradient and quasi-Newton methods, with applications to machine learning), linear programming (simplex, duality, sensitivity analysis), transportation and assignment problems, and game theory.

The weekly laboratory sessions use Python (NumPy, SciPy, SymPy, PuLP) to implement algorithms, use solvers and work through applied problems.

## Course Outcomes (COs)
1. Formulate engineering and management problems as optimization models (linear/nonlinear, unconstrained/constrained).

2. Analyse and solve optimization problems using optimality conditions, including Fermat’s rule, Lagrange multipliers and KKT conditions.

3. Apply and implement numerical optimization methods and linear programming algorithms (simplex, duality, transportation/assignment, game theory) and interpret their solutions and sensitivity.

4. Use modern computational tools (Python and optimization solvers) to solve practical optimization problems, including applications in machine learning.

## Program Outcome Mapping (PO Mapping)
| P1 | P2 | P3 | P4 | P5 | P6 | P7 | P8 | P9 | P10 | P11 | P12 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| X | X | X |  | X |  |  |  |  |  |  |  |

## Course Structure
| Module | Title & Description | No of Lectures |
|---|---|---|
| 1 | Introduction and Mathematical Preliminaries: optimization problem formulation, examples from engineering; convex sets and convex functions; review of gradients, Hessians and Taylor series. | 3 |
| 2 | Unconstrained Optimization: analytical solutions, first-order necessary conditions; second-order necessary and sufficient conditions; classification of stationary points. | 4 |
| 3 | Numerical Methods for Unconstrained Optimization: line search (golden section, Armijo backtracking); gradient and steepest descent; Newton's method; conjugate direction and conjugate gradient methods; quasi-Newton (BFGS); stochastic gradient descent (SGD) with application to machine learning. | 6 |
| 4 | Linear Programming: formulation of LPP; graphical method; nature of solutions; algebraic method; simplex method; Big-M and two-phase methods; revised simplex method. | 7 |
| 5 | Duality and Sensitivity Analysis: primal-dual relationships; dual simplex method; sensitivity (post-optimality) analysis. | 5 |
| 6 | Transportation and Assignment Problems: north-west corner rule, row-minimum method, Vogel's approximation method; u-v (MODI) method for optimality; assignment problem and Hungarian method. | 4 |
| 7 | Game Theory: two-person zero-sum games; pure and mixed strategies; 2 × n and m × 2 games; LPP formulation of m × n games. | 3 |
| 8 | Constrained Nonlinear Optimization: equality constraints and Lagrange multipliers; inequality constraints and Karush-Kuhn- Tucker (KKT) conditions; convex optimization problems; some numerical methods for constrained optimization. | 7 |
|  | Total | 39 |

| Lab | Experiment / Activity | Hours |
|---|---|---|
| 1 | Python refresher: NumPy, Matplotlib; contour and surface plots of objective functions. | 2 |
| 2 | Symbolic gradients and Hessians with SymPy; finding and classifying stationary points. | 2 |
| 3 | Line search methods: golden section search and Armijo backtracking. | 2 |
| 4 | Gradient / steepest descent: effect of step size and conditioning (Rosenbrock function). | 2 |
| 5 | Newton's method and BFGS; comparison with scipy.optimize.minimize. | 2 |
| 6 | Conjugate gradient for quadratic problems; gradient descent vs stochastic gradient descent for logistic regression on a real dataset. | 2 |
| 7 | LP modelling with PuLP; graphical solution of two-variable LPs. | 2 |
| 8 | Implementation of the tableau simplex method from scratch. | 2 |
| 9 | Duality and sensitivity analysis: dual values (shadow prices) and ranging from solver output. | 2 |
| 10 | Transportation and assignment problems (PuLP, scipy linear_sum_assignment); solving m × n matrix games via LP formulation. | 2 |
| 11 | Numerical methods for constrained optimization: penalty/barrier methods and projected gradient method; verification of KKT conditions. | 2 |
| 12 | Applied case study with CVXPY: support vector machine classification as a convex quadratic program; portfolio optimization. | 2 |
| 13 | Lab test / lab evaluation. | 2 |
|  | Total | 26 |

## Weekly Schedule / Lecture Plan
The source provides no separate weekly schedule.

## Evaluation / Grading Scheme
Tentative evaluation scheme.

| Component | Weightage |
|---|---|
| First in-semester | 20% |
| Second in-semester | 20% |
| End-semester | 45% |
| Lab assignments including lab attendance | 15% |
| **Total** | **100%** |

Attendance will be given due consideration. Marks from all components will be considered for grading. This is the tentative evaluation scheme; any minor change will be announced well in advance.

## Textbooks and References
Textbooks:

1. E. K. P. Chong, W.-S. Lu and S. H. Żak, An Introduction to Optimization:

With Applications to Machine Learning, 5th Edition, Wiley, 2023.

2. H. A. Taha, Operations Research: An Introduction, 11th Edition, Pearson, 2023.

References:

3. S. Boyd and L. Vandenberghe, Convex Optimization, Cambridge University Press, 2004.

4. D. G. Luenberger and Y. Ye, Linear and Nonlinear Programming, 5th Edition, Springer, 2021.

5. F. S. Hillier and G. J. Lieberman, Introduction to Operations Research, 11th Edition, McGraw-Hill, 2021.

6. M. P. Deisenroth, A. A. Faisal and C. S. Ong, Mathematics for Machine Learning, Cambridge University Press, 2020.

Software: Python (NumPy, SciPy, SymPy, Matplotlib, PuLP, CVXPY).

## Program Structure Context
Elective for B.Tech.

## Additional Notes
- **Policy status:** Latest course policy in the Winter 2026-27 collection.

## Downloads and Resources
| Resource | Type | Link |
|---|---|---|
| IE402_Optimization_Winter27 - Kuntal Som.pdf | PDF | [Download IE402_Optimization_Winter27 - Kuntal Som.pdf](https://ecampus.daiict.ac.in/webapp/intranet/index.jsp) |

## Document Metadata
| Field | Value |
|---|---|
| **Source PDF** | IE402_Optimization_Winter27 - Kuntal Som.pdf |
| **Teaching assignment sources** | Slots_Win_2026-27_v4 (1).xlsx and Shortname of faculties.xlsx |
| **Scraped Date** | 2026-12-19 |
| **Intranet Portal** | [DA-IICT Intranet](https://ecampus.daiict.ac.in/webapp/intranet/index.jsp) |
| **Academic Guidelines** | [DAU Academics](https://daiict.ac.in/academics) |
