package com.shopmind.internal;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.domain.entity.Inventory;
import com.shopmind.domain.entity.Product;
import com.shopmind.domain.entity.Sku;
import com.shopmind.domain.mapper.InventoryMapper;
import com.shopmind.domain.mapper.ProductMapper;
import com.shopmind.domain.mapper.SkuMapper;
import com.shopmind.internal.dto.ProductView;
import java.math.BigDecimal;
import java.util.List;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class ProductQueryServiceTest {

    private ProductMapper productMapper;
    private SkuMapper skuMapper;
    private InventoryMapper inventoryMapper;
    private ProductQueryService service;

    @BeforeAll
    static void initTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, Product.class);
        TableInfoHelper.initTableInfo(assistant, Sku.class);
        TableInfoHelper.initTableInfo(assistant, Inventory.class);
    }

    @BeforeEach
    void setUp() {
        productMapper = mock(ProductMapper.class);
        skuMapper = mock(SkuMapper.class);
        inventoryMapper = mock(InventoryMapper.class);
        service = new ProductQueryService(productMapper, skuMapper, inventoryMapper);
    }

    private static Product product(long id, String name, String category) {
        Product product = new Product();
        product.setId(id);
        product.setProductNo("P" + id);
        product.setName(name);
        product.setCategory(category);
        product.setBrand("ShopMind");
        product.setDescription("商品介绍");
        product.setMainImageUrl("/images/products/x1.png");
        product.setStatus(1);
        return product;
    }

    private static Sku sku(long id, long productId, String name, String price) {
        Sku sku = new Sku();
        sku.setId(id);
        sku.setProductId(productId);
        sku.setSkuNo("S" + id);
        sku.setName(name);
        sku.setPrice(new BigDecimal(price));
        sku.setStatus(1);
        return sku;
    }

    private static Inventory inventory(long id, long skuId, int available) {
        Inventory inventory = new Inventory();
        inventory.setId(id);
        inventory.setSkuId(skuId);
        inventory.setTotalStock(available);
        inventory.setAvailableStock(available);
        inventory.setLockedStock(0);
        return inventory;
    }

    private void stubProducts() {
        when(productMapper.selectList(any())).thenReturn(List.of(
                product(1001L, "无线蓝牙降噪耳机 X1", "数码配件"),
                product(1004L, "轻薄双肩包 15.6 英寸", "箱包")));
        when(skuMapper.selectList(any())).thenReturn(List.of(
                sku(2001L, 1001L, "曜石黑", "299.00"),
                sku(2004L, 1004L, "深空灰", "129.00")));
        when(inventoryMapper.selectList(any())).thenReturn(List.of(
                inventory(1L, 2001L, 120),
                inventory(2L, 2004L, 0)));
    }

    @Test
    void searchWithBlankKeywordListsActiveProductsWithSkusAndStock() {
        stubProducts();

        List<ProductView> result = service.search("", null, 10);

        assertEquals(2, result.size());
        assertEquals("1001", result.get(0).productId());
        assertEquals("/images/products/x1.png", result.get(0).mainImageUrl());
        assertEquals("IN_STOCK", result.get(0).skus().get(0).stockStatus());
        assertEquals("OUT_OF_STOCK", result.get(1).skus().get(0).stockStatus());
        assertTrue(result.get(0).inStock());
        @SuppressWarnings("unchecked")
        ArgumentCaptor<LambdaQueryWrapper<Product>> captor = ArgumentCaptor.forClass(LambdaQueryWrapper.class);
        verify(productMapper).selectList(captor.capture());
        String sql = captor.getValue().getSqlSegment();
        assertTrue(sql.contains("status"), "应只查询在售商品: " + sql);
        assertTrue(!sql.contains("name LIKE"), "空关键词不应拼接 LIKE 条件: " + sql);
    }

    @Test
    void searchWithKeywordAndCategoryMatchesKeywordFieldsAndCategory() {
        stubProducts();

        List<ProductView> result = service.search(" 降噪 ", "数码配件", 5);

        assertEquals(2, result.size());
        @SuppressWarnings("unchecked")
        ArgumentCaptor<LambdaQueryWrapper<Product>> captor = ArgumentCaptor.forClass(LambdaQueryWrapper.class);
        verify(productMapper).selectList(captor.capture());
        String sql = captor.getValue().getSqlSegment();
        assertTrue(sql.contains("name LIKE") || sql.contains("name"), "应匹配商品名: " + sql);
        assertTrue(sql.contains("description"), "应匹配商品描述: " + sql);
        assertTrue(sql.contains("category"), "应包含 category 过滤: " + sql);
    }

    @Test
    void categoriesReturnsDistinctActiveCategories() {
        Product earphone = product(1001L, "无线蓝牙降噪耳机 X1", "数码配件");
        Product keyboard = product(1005L, "机械键盘 K8", "数码配件");
        Product bag = product(1004L, "轻薄双肩包 15.6 英寸", "箱包");
        when(productMapper.selectList(any())).thenReturn(List.of(earphone, keyboard, bag));

        List<String> result = service.categories();

        assertEquals(List.of("数码配件", "箱包"), result);
        @SuppressWarnings("unchecked")
        ArgumentCaptor<LambdaQueryWrapper<Product>> captor = ArgumentCaptor.forClass(LambdaQueryWrapper.class);
        verify(productMapper).selectList(captor.capture());
        String sql = captor.getValue().getSqlSegment();
        assertTrue(sql.contains("status"), "应只统计在售商品: " + sql);
    }

    @Test
    void listAllReturnsActiveProductsSortedByCategory() {
        stubProducts();

        List<ProductView> result = service.listAll();

        assertEquals(2, result.size());
        assertEquals("无线蓝牙降噪耳机 X1", result.get(0).name());
        assertEquals("商品介绍", result.get(0).description());
        assertTrue(result.get(0).skus().size() == 1);
        @SuppressWarnings("unchecked")
        ArgumentCaptor<LambdaQueryWrapper<Product>> captor = ArgumentCaptor.forClass(LambdaQueryWrapper.class);
        verify(productMapper).selectList(captor.capture());
        String sql = captor.getValue().getSqlSegment();
        assertTrue(sql.contains("status"), "应只查询在售商品: " + sql);
        assertTrue(sql.contains("category"), "按类目排序用于总览分组: " + sql);
    }

    @Test
    void searchRejectsTooLongKeywordAndCategoryAndInvalidLimit() {
        ApiException keywordEx = assertThrows(ApiException.class,
                () -> service.search("a".repeat(51), null, 5));
        assertEquals(ErrorCode.VALIDATION_FAILED, keywordEx.errorCode());

        ApiException categoryEx = assertThrows(ApiException.class,
                () -> service.search("耳机", "c".repeat(65), 5));
        assertEquals(ErrorCode.VALIDATION_FAILED, categoryEx.errorCode());

        ApiException limitEx = assertThrows(ApiException.class,
                () -> service.search("耳机", null, 11));
        assertEquals(ErrorCode.VALIDATION_FAILED, limitEx.errorCode());
    }
}
