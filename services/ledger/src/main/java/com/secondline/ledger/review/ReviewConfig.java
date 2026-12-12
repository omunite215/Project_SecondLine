package com.secondline.ledger.review;

import java.time.Clock;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** OM-20 / ADR-022: reviewer list + token issuer (web only; the migrator never loads them). */
@Configuration(proxyBeanMethods = false)
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
public class ReviewConfig {
    @Bean
    ReviewUsers reviewUsers(@Value("${ledger.review.users-path:}") String path) {
        return ReviewUsers.load(path);
    }

    @Bean
    ReviewTokens reviewTokens(ReviewUsers users) {
        return new ReviewTokens(users, Clock.systemUTC());
    }
}
