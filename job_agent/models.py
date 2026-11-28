from dataclasses import dataclass


@dataclass
class Job:
    id: str            # "<source>:<native id>", stable across runs
    source: str        # linkedin | greenhouse | lever | manual
    company: str
    title: str
    location: str
    url: str
    description: str   # plain text; may be empty for LinkedIn alerts we couldn't enrich
