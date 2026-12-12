package com.secondline.ledger.review;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;

/** OM-20 / ADR-022: the shipped synthetic reviewers load and cover every role; a bad file stops the start. */
class OM_20_ReviewUsersTest {
    @Test
    void OM_20_shippedUsersCoverEveryRole() {
        ReviewUsers u = ReviewUsers.load(Path.of("../../infra/review/users.json").toAbsolutePath().toString());
        assertThat(u.ids().stream().map(id -> u.find(id).orElseThrow().role()).collect(Collectors.toSet()))
                .containsExactlyInAnyOrderElementsOf(Arrays.asList(ReviewUsers.Role.values()));
        assertThat(u.ids()).allMatch(id -> id.startsWith("usr_")); // never an agent id: makers of agent actions are agt_*
    }

    @Test
    void OM_20_unsetMeansNoUsersAndBadFilesFailClosed() throws Exception {
        assertThat(ReviewUsers.load("").ids()).isEmpty();
        Path bad = Files.createTempFile("users", ".json");
        Files.writeString(bad, "{\"users\":[{\"user_id\":\"usr_00000001\",\"role\":\"admin\"}]}");
        assertThatThrownBy(() -> ReviewUsers.load(bad.toString())).isInstanceOf(IllegalStateException.class);
        Files.writeString(bad, "{\"users\":[{\"user_id\":\"usr_00000001\",\"role\":\"checker\"},{\"user_id\":\"usr_00000001\",\"role\":\"maker\"}]}");
        assertThatThrownBy(() -> ReviewUsers.load(bad.toString())).isInstanceOf(IllegalStateException.class);
        assertThatThrownBy(() -> ReviewUsers.load("/nonexistent/users.json")).isInstanceOf(IllegalStateException.class);
    }
}
