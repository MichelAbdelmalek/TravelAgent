package com.travelagent.web.contract;

/** Contract 1.10: the answer to the one question of an AWAITING_INPUT job (closed choice ids only). */
public record PlanAnswer(String questionId, String choiceId) {
}
