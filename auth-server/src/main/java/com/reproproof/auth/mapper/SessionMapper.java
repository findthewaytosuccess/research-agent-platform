package com.reproproof.auth.mapper;

import com.reproproof.auth.entity.UserAccount;
import java.time.LocalDateTime;
import org.apache.ibatis.annotations.Param;

public interface SessionMapper {
    int insert(@Param("tokenHash") String tokenHash, @Param("userId") long userId,
               @Param("createdAt") LocalDateTime createdAt, @Param("expiresAt") LocalDateTime expiresAt);
    UserAccount findActiveUser(@Param("tokenHash") String tokenHash, @Param("now") LocalDateTime now);
    int deleteByToken(@Param("tokenHash") String tokenHash, @Param("userId") long userId);
    int deleteByUser(@Param("userId") long userId);
    int deleteExpiredByUser(@Param("userId") long userId, @Param("now") LocalDateTime now);
}
