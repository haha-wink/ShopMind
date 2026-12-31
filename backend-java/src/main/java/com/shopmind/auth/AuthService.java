package com.shopmind.auth;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.shopmind.auth.dto.LoginRequest;
import com.shopmind.auth.dto.LoginResponse;
import com.shopmind.auth.dto.RegisterRequest;
import com.shopmind.auth.dto.UserView;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.domain.entity.User;
import com.shopmind.domain.mapper.UserMapper;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;

@Service
public class AuthService {

    private final UserMapper userMapper;
    private final PasswordEncoder passwordEncoder;
    private final JwtService jwtService;

    public AuthService(UserMapper userMapper, PasswordEncoder passwordEncoder, JwtService jwtService) {
        this.userMapper = userMapper;
        this.passwordEncoder = passwordEncoder;
        this.jwtService = jwtService;
    }

    public LoginResponse login(LoginRequest request) {
        String username = request.username().trim();
        User user = userMapper.selectOne(new LambdaQueryWrapper<User>().eq(User::getUsername, username));
        boolean matched = false;
        if (user != null && Integer.valueOf(1).equals(user.getStatus())) {
            try {
                matched = passwordEncoder.matches(request.password(), user.getPasswordHash());
            } catch (IllegalArgumentException ignored) {
                matched = false;
            }
        }
        if (!matched) {
            throw new ApiException(ErrorCode.AUTH_UNAUTHORIZED, "用户名或密码错误");
        }
        String token = jwtService.generate(user.getId(), user.getUsername());
        UserView view = new UserView(String.valueOf(user.getId()), user.getUsername(), user.getNickname());
        return new LoginResponse(token, "Bearer", jwtService.expireSeconds(), view);
    }

    public LoginResponse register(RegisterRequest request) {
        String username = request.username().trim();
        String nickname = request.nickname().trim();
        if (userMapper.selectCount(new LambdaQueryWrapper<User>().eq(User::getUsername, username)) > 0) {
            throw new ApiException(ErrorCode.CONFLICT, "用户名已被注册");
        }
        User user = new User();
        user.setUsername(username);
        user.setPasswordHash(passwordEncoder.encode(request.password()));
        user.setNickname(nickname);
        user.setStatus(1);
        try {
            userMapper.insert(user);
        } catch (DuplicateKeyException ex) {
            throw new ApiException(ErrorCode.CONFLICT, "用户名已被注册");
        }
        String token = jwtService.generate(user.getId(), user.getUsername());
        UserView view = new UserView(String.valueOf(user.getId()), user.getUsername(), user.getNickname());
        return new LoginResponse(token, "Bearer", jwtService.expireSeconds(), view);
    }
}
