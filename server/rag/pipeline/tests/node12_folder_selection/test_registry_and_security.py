"""Stage 12.2 tests: Hierarchical Registry, Path Safety, RBAC Zero-Leak, Lifecycle & Degraded Mode."""
from __future__ import annotations

import json
from pathlib import Path

from pipeline.folder_selection import (
    AuthorizedFolderRegistry,
    FolderScopeStrategy,
    FolderSelectionEngine,
    PlanningCoverageStatus,
    RegistryHealthStatus,
    ancestor_folder_ids,
    build_folder_selection_input,
    canonicalize_folder_path,
    folder_matches_or_descendant,
    is_safe_folder_path,
)
from pipeline.understanding.semantic_schemas import AuthorizationScope


class TestPathSafetyAndCanonicalization:
    def test_spaces_and_unicode_preserved(self):
        assert canonicalize_folder_path("data/academics/course policies/autumn/CT437.md", strip_filename=True) == (
            "academics/course policies/autumn"
        )
        assert canonicalize_folder_path("data/announcements/ગુજરાતી_નોટિસ/Notice.md", strip_filename=True) == (
            "announcements/ગુજરાતી_નોટિસ"
        )
        assert canonicalize_folder_path("data/student&faculty/clubs.md", strip_filename=True) == "student_faculty"

    def test_path_traversal_and_malformed_rejected(self):
        bad_paths = [
            "../etc/passwd",
            "academics/../../internal_policies",
            "/etc/passwd",
            "C:\\Windows\\System32",
            "academics\x00/secret",
            "academics/\nsecret",
            "",
        ]
        for bp in bad_paths:
            assert not is_safe_folder_path(bp)
            assert canonicalize_folder_path(bp) is None

    def test_prefix_bypass_prevented(self):
        assert folder_matches_or_descendant("academics/course policies/autumn", "academics/course policies")
        assert folder_matches_or_descendant("academics/course policies", "academics/course policies")
        assert not folder_matches_or_descendant("academics/course policies_old", "academics/course policies")
        assert not folder_matches_or_descendant("academics/course policies_old/legacy", "academics/course policies")

    def test_ancestors(self):
        assert ancestor_folder_ids("academics/course policies/autumn") == (
            "academics",
            "academics/course policies",
        )
        assert ancestor_folder_ids("policies") == ()


class TestAuthorizedRegistryAndZeroLeak:
    def test_hierarchy_derived_programmatically(self, sample_registry: AuthorizedFolderRegistry):
        view = sample_registry.get_authorized_view("superadmin", ("public", "student", "faculty", "superadmin"))
        assert "academics/course policies/autumn" in view.folders
        assert "academics/course policies" in view.folders
        assert "academics" in view.folders
        assert view.folders["academics/course policies/autumn"].parent_folder_id == "academics/course policies"
        assert "academics/course policies/autumn" in view.folders["academics/course policies"].child_folder_ids
        assert view.folders["academics/course policies/autumn"].depth == 2

    def test_public_role_never_sees_restricted_folder_or_mixed_folder_secrets(
        self, sample_registry: AuthorizedFolderRegistry
    ):
        pub_view = sample_registry.get_authorized_view("public", ("public",))
        # internal_policies is faculty/superadmin-only -> MUST NOT exist in public view
        assert "internal_policies" not in pub_view.folders
        assert "academics/course policies/autumn" not in pub_view.folders  # student/faculty only in fixture

        # policies is mixed-auth: public sees ONLY the public doc, never the superadmin audit doc
        pol = pub_view.folders["policies"]
        assert pol.has_mixed_authorization is True
        assert pol.document_count == 1
        assert pol.chunk_count == 1
        assert all("SUPERSECRET" not in t for t in pol.sample_titles)
        assert all("supersecret" not in kw for kw in pol.keywords)

        # superadmin sees both docs in policies and sees internal_policies
        admin_view = sample_registry.get_authorized_view("superadmin", ("public", "student", "faculty", "superadmin"))
        assert "internal_policies" in admin_view.folders
        assert admin_view.folders["policies"].document_count == 2

    def test_filename_vs_metadata_mismatch_tracked_with_auth_scoping(
        self, sample_registry: AuthorizedFolderRegistry
    ):
        student_view = sample_registry.get_authorized_view("student", ("public", "student"))
        autumn_prof = student_view.folders["academics/course policies/autumn"]
        assert len(autumn_prof.metadata_mismatches) == 1
        mm = autumn_prof.metadata_mismatches[0]
        assert mm.field_name == "academic_year"
        assert mm.path_value == "2025"
        assert mm.metadata_value == "2026-27"

    def test_fail_closed_on_missing_authorization(self, sample_engine: FolderSelectionEngine):
        fs_input = build_folder_selection_input(
            request_id="req-no-auth",
            original_query="What is the attendance policy?",
            authorization_scope=AuthorizationScope(effective_role="", allowed_roles=()),
        )
        res = sample_engine.plan(fs_input)
        assert res.degraded is True
        assert "FAIL_CLOSED_MISSING_AUTHORIZATION" in res.reason_codes
        assert len(res.dispatchable_plans) == 0
        assert res.requirement_plans[0].coverage_status == PlanningCoverageStatus.BLOCKED

    def test_unavailable_registry_falls_back_to_broad_authorized(self):
        unavail = AuthorizedFolderRegistry.unavailable(reason="disk_io_error")
        engine = FolderSelectionEngine(registry=unavail)
        fs_input = build_folder_selection_input(
            request_id="req-unavail",
            original_query="What are the placement statistics?",
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = engine.plan(fs_input)
        assert res.degraded is True
        assert res.registry_health == RegistryHealthStatus.UNAVAILABLE
        assert res.overall_strategy == FolderScopeStrategy.BROAD_AUTHORIZED
        assert res.requirement_plans[0].boost_config.hard_restrict_to_folders is False

    def test_atomic_reload_updates_version_and_preserves_on_corruption(self, tmp_path: Path):
        meta_file = tmp_path / "metadata.json"
        meta_file.write_text(
            json.dumps([{"chunk_id": "1", "relative_path": "data/placements/p1.md", "authorization": ["public"], "title": "P1"}]),
            encoding="utf-8",
        )
        reg = AuthorizedFolderRegistry.from_vector_store(meta_file)
        v1 = reg.version
        assert "placements" in reg.get_authorized_view("public", ("public",)).folders

        # Update file with new folder and reload
        meta_file.write_text(
            json.dumps([
                {"chunk_id": "1", "relative_path": "data/placements/p1.md", "authorization": ["public"], "title": "P1"},
                {"chunk_id": "2", "relative_path": "data/events/e1.md", "authorization": ["public"], "title": "E1"},
            ]),
            encoding="utf-8",
        )
        reg.reload()
        assert reg.version != v1
        assert "events" in reg.get_authorized_view("public", ("public",)).folders

        # Corrupt file -> reload keeps previous valid snapshot atomically
        v2 = reg.version
        meta_file.write_text("{broken json", encoding="utf-8")
        reg.reload()
        assert reg.version == v2
        assert reg.health == RegistryHealthStatus.HEALTHY
