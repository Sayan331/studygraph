"""
test_channels.py - seed channel loading and selection (pure; reads the real config/channels.yaml).
"""
from app.ingestion.channels import domains_for_topics, fallback_channels, load_seed_channels, match_preferred, select_channels


def test_shipped_seed_list_is_complete_and_has_real_ids():
    seeds = load_seed_channels()
    assert len(seeds) == 14
    assert all(s.channel_id.startswith("UC") and s.uploads_playlist_id == "UU" + s.channel_id[2:] for s in seeds)
    assert len({s.channel_id for s in seeds}) == 14


def test_topics_pick_domains_by_whole_words():
    assert domains_for_topics(["RAG"]) == {"rag"}
    assert domains_for_topics(["machine learning and AI"]) == {"ai-ml"}
    assert domains_for_topics(["Rust ownership"]) == set()
    assert domains_for_topics(["training"]) == set()          # 'ai' inside 'training' is not a word match


def test_rag_selects_rag_tagged_channels_and_unknown_topics_fall_back_to_all():
    seeds = load_seed_channels()
    assert {"LangChain", "James Briggs"} <= {c.name for c in select_channels(["RAG"], seeds)}
    assert "3Blue1Brown" not in {c.name for c in select_channels(["RAG"], seeds)}
    assert len(select_channels(["Rust ownership"], seeds)) == 14


def test_preferred_channels_match_by_handle_or_name_and_report_leftovers():
    seeds = load_seed_channels()
    matched, left = match_preferred(["@StatQuest", "krish naik", "@someoneelse", "Some Name", "campusx"], seeds)
    assert [m.name for m in matched] == ["StatQuest", "Krish Naik", "CampusX"]
    assert left == ["@someoneelse", "Some Name"]


def test_rag_topics_have_an_ai_ml_second_tier_that_excludes_the_first_tier():
    seeds = load_seed_channels()
    first = {c.name for c in select_channels(["RAG"], seeds)}
    second = {c.name for c in fallback_channels(["RAG"], seeds)}
    assert second and not (first & second) and "3Blue1Brown" in second and "LangChain" not in second
    assert fallback_channels(["machine learning and AI"], seeds) == [] and fallback_channels(["Rust"], seeds) == []
