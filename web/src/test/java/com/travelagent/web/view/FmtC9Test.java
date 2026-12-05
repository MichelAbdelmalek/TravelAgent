package com.travelagent.web.view;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.travelagent.web.contract.PlanResult.EntryResearchInfo;
import com.travelagent.web.contract.PlanResult.TravelerVisa;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class FmtC9Test {
    private final Fmt fmt = new Fmt();

    private static TravelerVisa tv(String ref, String req) {
        return new TravelerVisa(ref, req, null, null, null, null, null, null, null, null, null, null, null, null, null);
    }

    @Test
    void appliesToListsOnlyVisaTravellers() {
        var names = Map.of("t1", "Jane", "t2", "Sam", "t3", "Lee");
        String who = fmt.appliesTo(List.of(tv("t1", "VISA_REQUIRED"), tv("t2", "VISA_FREE"), tv("t3", "UNKNOWN")), names);
        assertEquals("Jane, Lee", who);
        assertNull(fmt.appliesTo(List.of(tv("t2", "VISA_FREE")), names));
    }

    @Test
    void severalRowsEachGetTheirOwnReason() {
        var a = new EntryResearchInfo("EG", "GR", "NOT_FOUND", "ROBOTS_DISALLOWED", "2026-12-05", null, null);
        var b = new EntryResearchInfo("US", "GR", "NOT_FOUND", "SOURCE_PAUSED", "2026-12-05", null, null);
        var lines = fmt.researchLines(List.of(a, b));
        assertEquals(2, lines.size());
        assertTrue(lines.get(0).text().startsWith("Automatic check, EG passport: The official site does not allow automated reading"));
        assertTrue(lines.get(1).text().contains("failed shortly before"));
    }

    @Test
    void unknownReasonIsIgnored() {
        var a = new EntryResearchInfo("EG", "GR", "NOT_FOUND", "SOMETHING_NEW", null, null, null);
        assertTrue(fmt.researchLines(List.of(a)).isEmpty());
    }
}
