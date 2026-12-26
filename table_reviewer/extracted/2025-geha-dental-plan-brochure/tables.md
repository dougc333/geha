# Database tables: 2025 GEHA dental plan brochure

Source: `2025-geha-dental-plan-brochure.pdf` (FEDVIP, GEHA Connection Dental Federal, plan year 2025). Page numbers are PDF pages.

These are saved as files. They have not been loaded into a database yet.

## Database tables

| Table name | Rows saved | Pages | Files |
|---|---:|---|---|
| `qualifying_life_events` | 10 of 10 | 10, 11 | `qualifying_life_events.html`, `qualifying_life_events.json` |
| `enrollment` | 59 (draft for review) | 7, 8, 9, 11, 12 | `enrollment/enrollment.html`, `enrollment/enrollment.json` |
| `premium_rating_areas` | 335 | 55 | `premiums/premium_rating_areas.html`, `premiums/premium_rating_areas.json` |
| `premium_rates` | 60 of 60 | 56 | `premiums/premium_rates.html`, `premiums/premium_rates.json` |
| `dental_procedures` | 375 of 375 | 20, 21, 22, 24, 25, 26, 28, 29, 30, 31, 32, 33, 34, 35, 37 | `dental_procedures.html`, `dental_procedures.json` |

`dental_procedures` is complete, with the rule printed above each group of codes.

### Columns in `qualifying_life_events`

`document_id`, `document`, `program`, `plan`, `plan_year`, `source_page`, `printed_page`, `event`, `not_enrolled_to_enrolled`, `increase_enrollment`, `decrease_enrollment`, `cancel`, `change_plan`, `condition`, `condition_applies_to`, `footnote`

### Columns in `dental_procedures`

`document_id`, `document`, `program`, `plan`, `plan_year`, `source_page`, `printed_page`, `class`, `class_name`, `category`, `code`, `entry`, `description`, `limits`, `alternate_benefit`, `shared_rule`, `shared_rule_basis`

## Named boxes that are not database tables

These have a snake_case name in the reviewer, but no database table is built from them.

| Page | Name | Approved |
|---:|---|---|
| 18 | `annual_benefit_maximum` | Yes |
| 18 | `lifetime_benefit_maximum` | Yes |
| 18 | `in_network_services` | Yes |
| 18 | `out_of_network_services` | Yes |
| 18 | `emergency_services` | Yes |
| 18 | `plan_allowance` | Yes |
| 18 | `private_contract` | Yes |
| 19 | `if_we_overpay_you` | Yes |
| 19 | `subrogation` | Yes |
| 19 | `federal_laws` | Yes |
| 19 | `in_progress_treatment` | Yes |
| 38 | `international_claims_payment` | Yes |
| 38 | `finding_an_international_provider` | Yes |
| 38 | `filing_international_claims` | Yes |
| 38 | `customer_service_website_and_phone_numbers` | Yes |
| 38 | `international_rates` | Yes |
| 42 | `how_to_file_a_claim_for_covered_services` | Yes |
| 43 | `how_to_file_a_claim_for_covered_services_continued` | Yes |
| 43 | `international_claims` | Yes |
| 43 | `deadline_for_filing_your_claim` | Yes |
| 43 | `disputed_claims_process` | Yes |
| 45 | `accidental_bodily_injury_definition` | Yes |
| 45 | `adjunctive_dental_care_definition` | Yes |
| 45 | `annual_benefit_maximum_definition` | Yes |
| 45 | `annuitants_definition` | Yes |
| 45 | `benefeds_definition` | Yes |
| 45 | `benefits_definition` | Yes |
| 45 | `calendar_year_definition` | Yes |
| 45 | `class_a_services_definition` | Yes |
| 45 | `class_b_services_definition` | Yes |
| 45 | `class_c_services_definition` | Yes |
| 45 | `class_d_services_definition` | Yes |
| 45 | `coinsurance_definition` | Yes |
| 45 | `copay_copayment_definition` | Yes |
| 45 | `cosmetic_procedure_definition` | Yes |
| 45 | `covered_provider_definition` | Yes |
| 46 | `covered_service_definition` | Yes |
| 46 | `debarred_definition` | Yes |
| 46 | `deductible_definition` | Yes |
| 46 | `enrollee_definition` | Yes |
| 46 | `fedvip_definition` | Yes |
| 46 | `generally_accepted_dental_protocols_definition` | Yes |
| 46 | `in_progress_treatment_definition` | Yes |
| 46 | `incur_incurred_definition` | Yes |
| 46 | `maximum_allowable_charge_definition` | Yes |
| 46 | `plan_allowance_definition` | Yes |
| 46 | `pre_determination_definition` | Yes |
| 46 | `provider_change_definition` | Yes |
| 46 | `service_dates_definition` | Yes |
| 46 | `sponsor_definition` | Yes |
| 46 | `subrogation_definition` | Yes |
| 47 | `tei_certifying_family_member_definition` | Yes |
| 47 | `tricare_eligible_individual_tei_family_member_definition` | Yes |
| 47 | `we_us_definition` | Yes |
| 47 | `you_definition` | Yes |
