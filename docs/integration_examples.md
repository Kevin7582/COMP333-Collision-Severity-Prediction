# Non-identifying integration examples for Phase 1

These are actual rows from the completed 2025 integration, summarized without crash IDs, street names, exact locations, exact timestamps or injury/death counts. Distances and scores are rounded for presentation. These examples are maintained here; the pipeline does not generate separate example files.

| Case | Road evidence | Weather evidence | Result |
| --- | --- | --- | --- |
| Successful link, Queens | Three road candidates; selected road 0.729 m away; name similarity 1.000; combined score 0.995; runner-up margin 0.645 | Station 6.508 km away; observation at crash time | Both links accepted; target 1 |
| Ambiguous road, Brooklyn | Seven candidates; best road 6.202 m away with name similarity 1.000, but score margin only 0.046 | Station 10.932 km away; observation four minutes earlier | Road left unmatched because margin is below 0.08; weather retained; target 0 |
| Rejected road, borough unavailable | Four candidates; best road only 0.522 m away, but name similarity 0.435 | Station 7.421 km away; observation nine minutes earlier | Road left unmatched because the name evidence is insufficient; weather retained; target 1 |
| Unmatched location, Queens | Invalid/missing crash coordinates; no spatial candidates generated | No geographical station assignment possible | Crash retained with both links null; target 0 |

