This is a Lean Simulator for   2027-geha-dental-plan-brochure.pdf which creates 
5,987 testcases

5,987 is the exact Cartesian product printed by lean --run Eligibility.lean. 

35 Applicant cases (PDF pp. 7–8, 50): all 12 applicant categories across every combination of known / unknown (yes, no, not_known) facts and all 6 annuity kinds.

5,952 Dependent cases (PDF p. 8): 2 (Federal vs. TRICARE) × 6 (relations) × 31 (ages 0–30) × 2 (married) × 2 (student) × 2 (incapable) × 2 (lives with member) = 5,952.

Total: 35 + 5,952 = 5,987 exhaustive cases.


cd /Users/dc/geha/lean_simulator
npm run dev

http://localhost:5185/