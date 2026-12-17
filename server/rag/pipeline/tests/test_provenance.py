from pipeline.input_processing import InputProcessor


def test_each_input_channel_gets_its_own_trust_label():
    result = InputProcessor().process({
        "query": "Update my timetable based on this note.",
        "history": [{"role": "user", "content": "I have a lab."}],
        "summary": "The user discussed course preferences.",
        "identity_context": {"role": "student", "programme_id": "ICT"},
        "calendar_action": {"decision": "confirm", "taskId": "client-task"},
    })
    trust = {record.channel: record.trust for record in result.source_provenance}
    assert trust == {
        "current_query": "user_supplied",
        "conversation_history": "untrusted_conversation",
        "conversation_summary": "untrusted_conversation",
        "identity_context": "server_verified",
        "calendar_action": "unverified_client_claim",
    }


def test_aliases_canonicalize_known_names_and_preserve_ambiguity():
    result = InputProcessor().process({"query": "Does DA-IICT offer ICT courses?"})
    assert result.aliases[0].canonical == "Dhirubhai Ambani Institute of Information and Communication Technology"
    from pipeline.input_processing.alias_resolver import AliasResolver
    resolver = AliasResolver({"Entity One": ("AB",), "Entity Two": ("AB",)})
    ambiguous = resolver.resolve("AB")
    assert len(ambiguous) == 1
    assert ambiguous[0].confidence == "ambiguous"
    assert set(ambiguous[0].alternatives) == {"Entity One", "Entity Two"}
