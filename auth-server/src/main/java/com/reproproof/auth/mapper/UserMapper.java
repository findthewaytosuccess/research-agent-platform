package com.reproproof.auth.mapper;

import com.reproproof.auth.entity.UserAccount;
import java.time.LocalDateTime;
import org.apache.ibatis.annotations.Param;

public interface UserMapper {
    UserAccount findByPhone(@Param("phone") String phone);
    UserAccount findByPhoneForUpdate(@Param("phone") String phone);
    UserAccount findByIdForUpdate(@Param("id") long id);
    int insert(@Param("phone") String phone, @Param("passwordHash") String passwordHash,
               @Param("now") LocalDateTime now);
    int updatePassword(@Param("id") long id, @Param("passwordHash") String passwordHash,
                       @Param("now") LocalDateTime now);
}
