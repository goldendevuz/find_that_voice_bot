INLINE SEARCH RULES:

EMPTY QUERY CASE:
IF query == "" AND no audio exists:
→ return localized message:
"❗ Siz hali audio qo‘shmagansiz"

SEARCH RULE:
Always filter:
is_active=True AND is_archived=False

BEHAVIOR:
- return only valid active audio
- ignore archived data
- reject invalid or null audio entries

LANGUAGE:
Response must follow /lang setting (UZ/RU/EN)
No mixed language output allowed
