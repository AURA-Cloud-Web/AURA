"""Build lexical/entity files and coverage manifest without contacting Pinecone.

Run from repo root: PYTHONPATH=server:server/rag python -m
pipeline.ingestion.build_retrieval_bundle --output /path/to/new/bundle
Publish this directory together with vectors generated from its metadata.json.
"""
import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def source_file_hash(text):
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def source_corpus_hash(relative_file_hashes):
    digest = hashlib.sha256()
    for name, file_hash in sorted(relative_file_hashes.items()):
        digest.update(f"{name}\0{file_hash}\n".encode("utf-8"))
    return digest.hexdigest()


def source_roles(metadata):
    from access_control import ROLE_ALLOWED_SETS
    value = metadata.get('authorization', metadata.get('authorisation'))
    roles = [value] if isinstance(value, str) else value
    if not isinstance(roles, list) or not roles or not all(isinstance(role, str) for role in roles):
        raise ValueError('Missing or invalid authorization')
    aliases = {'guest': 'public', 'admin': 'admin_staff'}
    roles = sorted({aliases.get(role, role) for role in roles})
    if not set(roles) <= ROLE_ALLOWED_SETS['superadmin']:
        raise ValueError('Unknown authorization role')
    if 'authorization' in metadata and 'authorisation' in metadata:
        if source_roles({'authorization': metadata['authorisation']}) != roles:
            raise ValueError('Conflicting authorization fields')
    return roles


def deduplicate_chunks(chunks):
    unique, documents = {}, defaultdict(list)
    for chunk in chunks:
        key = chunk['chunk_id']
        if key in unique:
            old = unique[key]
            if any(old.get(k) != chunk.get(k) for k in ('text', 'relative_path', 'authorization')):
                raise ValueError(f'Conflicting records share chunk ID {key}')
            continue
        unique[key] = dict(chunk)
        documents[chunk['document_id']].append(unique[key])
    for rows in documents.values():
        for index, row in enumerate(rows):
            row.update(chunk_index=index, total_chunks=len(rows))
    return list(unique.values()), len(chunks) - len(unique)


# Prefer the curated copies with explicit audience metadata and current policy details.
CANONICAL_SOURCE_ALIASES = {
    "academics/academic_policy_da-iict_student_code_of_conduct_and_dac_guidelines.md": "academics/academic_policy_student.md",
    "academics/academic_policy_da-iict_vehicle_rules_for_students.md": "academics/academic_policy_vehicle_rules_for_students.md",
    "academics/academic_policy_five-year_dual_degree_program.md": "academics/academic_policy_year_dual_degree_btech_and_mtech.md",
    "academics/careers/careers_faculty_position_electronics_and_vlsi_v2.md": "careers/careers_faculty_position_electronics_and_vlsi.md",
    "academics/careers/careers_faculty_position_humanities_social_sciences_v2.md": "careers/careers_faculty_position_humanities_social_sciences.md",
    "academics/careers/careers_old_positions_v2.md": "careers/careers_old_positions.md",
    "academics/leadership/board_of_governors_v2.md": "governance/board_of_governors.md",
    "academics/leadership/director_general_v2.md": "governance/director_general.md",
    "academics/leadership/executive_registrar_v2.md": "governance/executive_registrar.md",
    "academics/leadership/finance_committee_v2.md": "governance/finance_committee.md",
    "academics/leadership/founder_v2.md": "governance/founder.md",
    "achievements/achievements_3444.md": "achievements/an_achievement_of_our_btech_ict_student_nemin_shah.md",
    "achievements/anery_patel_secretary_ieee_ias_student_branch_chapter_btech_3rd_year_and_raksha.md": "achievements/anery_patel_secretary_ieee_ias_student_branch_chapter_btech_3rd_year_and_raksha_rank_vice_chair_ieee.md",
    "achievements/bishesh_oram_b_tech_2nd_year_received_a_special_mention_in_the_ecofin_of_the_hlc.md": "achievements/bishesh_oram_btech_2nd_year_received_a_special_mention_in_the_ecofin_of_the_hlcc_mun.md",
    "achievements/dadc_da_iict_dance_club_bagged_second_prize_at_reprise17_the_techno_cultural_fes.md": "achievements/dadc_da-iict_dance_club_bagged_second_prize_at_reprise17_the_techno-cultural_fest_of_pdpu.md",
    "achievements/music_club_bagged_the_first_prize_in_the_livewire_battle_of_the_bands_event_at_s.md": "achievements/music_club_bagged_the_first_prize_in_the_livewirebattle_of_the_bands_event_at_synapse17.md",
    "achievements/rajat_garg_b_tech_3rd_year_at_jodhpur_and_winning_the_high_commendation_at_the_t.md": "achievements/rajat_garg_btech_3rd_year_at_jodhpur_and_winning_the_high_commendation_at_the_thar_mun.md",
    "achievements/rajdeep_pinge_b_tech_4th_year_won_high_commendation_in_the_un_development_progra.md": "achievements/rajdeep_pinge_btech_4th_year_won_high_commendation_in_the_un_development_programme_undp_committee_at.md",
    "achievements/research_noteworthy_contributions_accomplishments.md": "research/accomplishments.md",
    "achievements/spcom_2022_best_student_paper_finalist_certificate.md": "achievements/daiict_ac_in_sites_default_files_news_file_spcom_best_paper_finalist_certificate.md",
    "achievements/sumeet_varma_secured_3rd_rank_in_india_and_189th_rank_in_the_world_in_the_pre_fi.md": "achievements/sumeet_varma_secured_3rd_rank_in_india_and_189th_rank_in_the_world_in_the_pre-final_round_of_google_.md",
    "achievements/this_prize_is_globally_awarded_to_the_student_branch_chapter_which_is_very_activ.md": "achievements/this_prize_is_globally_awarded_to_the_student_branch_chapter_which_is_very_active_in_terms_of_member.md",
    "achievements/three_of_our_b_tech_students_abhin_kakkad_piyush_ajmeria_and_rajat_garg_are_sele.md": "achievements/three_of_our_btech_students_abhin_kakkad_piyush_ajmeria_and_rajat_garg_are_selected_to_the_iim_ahmed.md",
    "administration/alumni_connect_vol_1_no_2_jan-mar_2026.md": "administration/daiict_ac_in_sites_default_files_other_files_alumni_connect_20_vol_1_no_2_jan_ma.md",
    "administration/daiict_ac_in_alumni_data_privacy_policy.md": "policies/alumni_data_privacy_policy.md",
    "administration/daiict_ac_in_nep_2020.md": "administration/national_education_policy_2020.md",
    "administration/daiict_ac_in_sites_default_files_other_files_aip_course_plan_proposal_pdf.md": "administration/course_plan_proposal_under_aip_anchor_institute_program.md",
    "administration/daiict_ac_in_sites_default_files_other_files_national_ragging_prevention_program.md": "administration/national_ragging_prevention_programme.md",
    "administration/daiict_ac_in_ugc_proforma.md": "administration/ugc_proforma.md",
    "administration/disciplinary_action_committee_dac_act_of_indiscipline_and_indicative_list_of_punishment.md": "administration/daiict_ac_in_sites_default_files_other_files_punishment_for_act_of_indiscipline_.md",
    "administration/gsirf_five_star_rating_certificate_2023.md": "administration/daiict_ac_in_sites_default_files_other_files_gsirf_certificate_2023_pdf.md",
    "administration/gsirf_five_star_rating_certificate_2024-25.md": "administration/daiict_ac_in_sites_default_files_other_files_gsirf_2024_2025_certificate_pdf.md",
    "administration/naac_cycle-2_self_study_report_ssr_submitted_2023.md": "administration/daiict_ac_in_sites_default_files_other_files_naac_cycle_2_ssr_submitted_2023_pdf.md",
    "administration/one_time_purchase_open_inquiry_electrical_items_oct_2025.md": "administration/daiict_ac_in_sites_default_files_other_files_one_time_purchase_open_inquiry_oct2.md",
    "administration/public_self-disclosure_2025.md": "administration/daiict_ac_in_sites_default_files_other_files_public_self_disclosure_2025_pdf.md",
    "administration/s4p_2025_closure_report.md": "administration/daiict_ac_in_sites_default_files_other_files_closure_report_s4p_2025_pdf.md",
    "administration/tender_ee2425001_replacement_of_window_ac_with_split_ac_sitc_buyback.md": "administration/daiict_ac_in_sites_default_files_other_files_tender_for_replacement_of_window_ac.md",
    "administration/tender_ee2526003_admin_parking_area_office_arrangement_terms_conditions.md": "administration/daiict_ac_in_sites_default_files_other_files_admin_parking_offices_arrangement_t.md",
    "administration/tender_ee2526003_admin_parking_office_arrangement_material_specification.md": "administration/daiict_ac_in_sites_default_files_other_files_admin_parking_office_arrangement_ma.md",
    "administration/tender_ee2526003_admin_parking_office_arrangement_part_a_civiloffice_works_boq.md": "administration/daiict_ac_in_sites_default_files_other_files_admin_parking_office_arrangement_ci.md",
    "administration/tender_ee2526003_admin_parking_office_arrangement_part_b_washroom_works_boq.md": "administration/daiict_ac_in_sites_default_files_other_files_admin_parking_office_arrangement_wa.md",
    "administration/tender_ee2526005_renovation_of_basketball_courts_2_nos.md": "administration/daiict_ac_in_sites_default_files_other_files_tender_renovation_of_basketball_cou.md",
    "administration/tender_ee2526006_annex_3_civil_works_diningwashroomcreche_facility.md": "administration/daiict_ac_in_sites_default_files_other_files_tender_no_ee2526006_annex_3_civil_w.md",
    "administration/tender_ee2526006_annex_4_make_and_model_list_diningwashroomcreche_facility.md": "administration/daiict_ac_in_sites_default_files_other_files_tender_no_ee2526006_annex_4_make_an.md",
    "administration/tender_ee2526007_annex_4_make_and_model_list_mess_washroom.md": "administration/daiict_ac_in_sites_default_files_other_files_tender_no_ee2526007_annex_4_make_an.md",
    "administration/tender_ee2526008_high_performance_computing_hpc_cluster.md": "administration/daiict_ac_in_sites_default_files_other_files_tender_ee2526008_high_performance_c.md",
    "administration/tender_ee2526009_180_kw_solar_roof_top_plant_technical_bid_boq.md": "administration/daiict_ac_in_sites_default_files_other_files_180_kw_solar_roof_top_plant_technic.md",
    "administration/tender_ee2526009_180_kw_solar_roof_top_plant_terms_conditions.md": "administration/daiict_ac_in_sites_default_files_other_files_180_kw_solar_roof_top_plant_t_c_pdf.md",
    "administration/tender_for_security_services_2026-27.md": "administration/daiict_ac_in_sites_default_files_other_files_tender_for_security_services_2026_2.md",
    "administration/tender_tc_wi-fi_set-up_for_refurbishing_of_cep_classrooms.md": "administration/daiict_ac_in_sites_default_files_other_files_tender_tandc_wi_fi_set_up_for_refur.md",
    "administration/the_dhirubhai_ambani_institute_of_information_and_communication_technology_act_2003.md": "administration/daiict_ac_in_sites_default_files_other_files_daiict_act_2003_pdf.md",
    "administration/the_dhirubhai_ambani_institute_of_information_and_communication_technology_amendment_act_2024.md": "administration/daiict_ac_in_sites_default_files_other_files_amended_da_iict_act_gazette_june_20.md",
    "administration/ugc_notification_change_of_name_to_dhirubhai_ambani_university.md": "administration/daiict_ac_in_sites_default_files_other_files_ugc_notification_change_of_name_dau.md",
    "administration/washroom_facility_faculty_staff_dining_hall_creche_admin_store_terms_conditions.md": "administration/daiict_ac_in_sites_default_files_other_files_washroom_facility_faculty_staff_din.md",
    "administration/washroom_renovation_of_students_mess_terms_conditions.md": "administration/daiict_ac_in_sites_default_files_other_files_washroom_renovation_of_students_mes.md",
    "events/infrastructure_sports_complex.md": "infrastructure/sports_complex.md",
    "events/sensitization_workshop_on_national_education_policy_nep_2020.md": "events/daiict_ac_in_events_6676.md",
    "infrastructure/sports_complex_v2.md": "infrastructure/sports_complex.md",
    "news_articles/news_6854.md": "news_articles/dau_celebrates_indias_79th_independence_day.md",
    "placements/daiict_ac_in_sites_default_files_other_files_placement_brochure_2025_26_pdf.md": "placements/placement_statistics_2025_26.md",
    "policies/dau_student_research_excellence_award.md": "policies/daiict_ac_in_sites_default_files_other_files_policy_student_research_excellence_.md",
    "policies/sop_healthcare_facilities_and_medical_emergencies.md": "policies/daiict_ac_in_sites_default_files_other_files_sop_healthcare_facilities_and_medic.md",
    "research/research_notewothy_contributions_accomplishments_prior_years.md": "research/prior_years_faculty_accomplishments.md",
    "student_services/committees/grievance_redressal_cell_v2.md": "policies/grievance_redressal_cell.md",
    "student_services/placements.md": "placements/placement_cell.md",
}


def source_aliases(documents):
    """Map reviewed copies and exact matches to one source per audience and scope.

    documents maps data-relative paths to (metadata, body). Similarity scores
    are deliberately excluded: shared templates can describe different cohorts.
    """
    from pipeline.ingestion.chunking.metadata_extractors import extract_academic_applicability

    scopes = {}
    for name, (metadata, body) in documents.items():
        scope = extract_academic_applicability(metadata, Path("data") / name, body)
        scopes[name] = (tuple(source_roles(metadata)), tuple(sorted(scope.items())))

    aliases = {}
    seen = {}
    for name in sorted(documents, key=lambda n: ("_v2" in Path(n).stem, n)):
        canonical = CANONICAL_SOURCE_ALIASES.get(name)
        if canonical in documents and scopes[name] == scopes[canonical]:
            aliases[name] = canonical
            continue
        metadata, body = documents[name]
        url = metadata.get("url")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")) or not body.strip():
            continue
        key = (url, " ".join(body.split()), scopes[name])
        if key in seen:
            aliases[name] = seen[key]
        else:
            seen[key] = name
    # A reviewed target can itself be an exact copy of another document.
    return {name: aliases.get(target, target) for name, target in aliases.items()}


def collect_canonical_sources(data):
    """Return (canonical_records, aliases, errors) sorted deterministically without broadening auth."""
    chunking = Path(__file__).parent / 'chunking'
    if str(chunking) not in sys.path:
        sys.path.insert(0, str(chunking))
    from parser import extract_frontmatter

    records, documents, errors = [], {}, []
    for path in sorted(data.rglob('*.md'), key=lambda p: ('_v2' in p.stem, str(p))):
        relative = path.relative_to(data).as_posix()
        # Directory READMEs are contributor inventories, not university facts.
        if path.name.lower() == 'readme.md':
            continue
        try:
            raw = path.read_text(encoding='utf-8')
            metadata, body = extract_frontmatter(raw)
            source_roles(metadata)
            documents[relative] = (metadata, body)
            records.append((path, relative, raw, metadata, body))
        except Exception as exc:
            errors.append(f'{relative}: {type(exc).__name__}: {exc}')
    aliases = source_aliases(documents)
    return [record for record in records if record[1] not in aliases], aliases, errors


def build(data, output):
    chunking = Path(__file__).parent / 'chunking'
    if str(chunking) not in sys.path:
        sys.path.insert(0, str(chunking))
    from process_corpus import process_markdown_file
    output.mkdir(parents=True, exist_ok=False)
    chunks, coverage = [], {}
    records, aliases, errors = collect_canonical_sources(data)
    for path, relative, raw, metadata, body in records:
        try:
            roles = source_roles(metadata)
            rows = process_markdown_file(path)
            file_hash = source_file_hash(raw)
            for row in rows:
                if source_roles(row) != roles:
                    raise ValueError('Chunk authorization differs from source')
                row['authorization'] = roles
                row['file_hash'] = file_hash
            coverage[relative] = len(rows)
            if body.strip() and not rows:
                errors.append(f'{relative}: zero chunks')
            chunks.extend(rows)
        except Exception as exc:
            errors.append(f'{relative}: {type(exc).__name__}: {exc}')
    chunks, duplicate_rows = deduplicate_chunks(chunks)
    counts = Counter(c['relative_path'].removeprefix('data/') for c in chunks)
    coverage.update(counts)
    manifest = {'coverage': coverage, 'aliases': aliases, 'errors': errors,
                'duplicate_chunk_rows_removed': duplicate_rows, 'chunk_count': len(chunks)}
    (output / 'coverage.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8', newline='\n')
    if errors:
        raise ValueError(f'{len(errors)} ingestion errors; see {output / "coverage.json"}')
    (output / 'metadata.json').write_text(json.dumps(chunks, ensure_ascii=False), encoding='utf-8', newline='\n')
    return seal(output, manifest)


def seal(output, manifest=None, corpus_version=None):
    """Rebuild entity mappings and checksums after embedding stamps metadata."""
    from pipeline.ingestion.build_entity_index import build_entity_index
    if manifest is None:
        manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('errors'):
        raise ValueError('Cannot seal a bundle with ingestion errors')
    chunks = json.loads((output / 'metadata.json').read_text(encoding='utf-8'))
    if not chunks or len({c['chunk_id'] for c in chunks}) != len(chunks):
        raise ValueError('Bundle must contain nonempty, uniquely identified chunks')
    manifest['chunk_count'] = len(chunks)
    build_entity_index(output / 'metadata.json', output / 'entity_index.json')
    manifest['sha256'] = {name: hashlib.sha256((output / name).read_bytes()).hexdigest()
                          for name in ('metadata.json', 'entity_index.json')}
    manifest['corpus_version'] = corpus_version or hashlib.sha256(json.dumps(manifest['sha256'], sort_keys=True).encode()).hexdigest()[:16]
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8', newline='\n')
    return manifest



if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seal', action='store_true', help='Reseal an existing bundle after embedding metadata changes')
    args = parser.parse_args()
    report = seal(args.output.resolve()) if args.seal else build(args.data.resolve(), args.output.resolve())
    print(f"Built {report['chunk_count']} chunks; version {report['corpus_version']}")
