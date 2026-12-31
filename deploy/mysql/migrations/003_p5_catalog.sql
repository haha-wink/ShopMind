-- ============================================================
-- P5 商品库扩充迁移（可重复执行）：新增服饰鞋帽/运动户外/家居生活/美妆个护类目商品
-- 应用方式（本地 Docker）：
--   docker cp deploy/mysql/migrations/003_p5_catalog.sql shopmind-mysql:/tmp/003.sql
--   docker exec shopmind-mysql mysql -uroot -pshopmind_mysql_root_dev_password --default-character-set=utf8mb4 shopmind < /tmp/003.sql
-- 说明：商品库以 MySQL 为唯一事实源；商品主图暂不新增素材（main_image_url 留空，前端自动隐藏）。
-- ============================================================

SET NAMES utf8mb4;

INSERT INTO `product` (`id`, `product_no`, `name`, `category`, `brand`, `description`, `main_image_url`, `status`) VALUES
(1005, 'P1005', '机械键盘 K8', '数码配件', 'ShopMind', '87 键热插拔机械键盘，PBT 键帽，支持有线/蓝牙双模连接，适合办公与游戏。', '', 1),
(1006, 'P1006', '简约托特包', '箱包', 'ShopMind', '大容量通勤托特包，轻质耐磨面料，可放 14 英寸笔记本与日常随身物品。', '', 1),
(1007, 'P1007', '纯棉休闲 T 恤', '服饰鞋帽', 'ShopMind', '精梳纯棉面料，透气亲肤，简约圆领版型，日常通勤与休闲百搭。', '', 1),
(1008, 'P1008', '轻量防风夹克', '服饰鞋帽', 'ShopMind', '轻量防风防泼水面料，可收纳便携设计，适合春秋通勤与户外出行。', '', 1),
(1009, 'P1009', '速干运动水壶', '运动户外', 'ShopMind', '500ml 食品级材质，单手开盖，防漏设计，适合跑步、健身与户外徒步。', '', 1),
(1010, 'P1010', '轻便防滑瑜伽垫', '运动户外', 'ShopMind', '加厚防滑 TPE 材质，回弹支撑好，附收纳绑带，适合居家瑜伽与拉伸训练。', '', 1),
(1011, 'P1011', '香薰加湿器', '家居生活', 'ShopMind', '静音大雾量，支持香薰精油，缺水自动断电，适合卧室与办公桌使用。', '', 1),
(1012, 'P1012', '纯棉四件套', '家居生活', 'ShopMind', '60 支长绒棉，亲肤柔软，包含被套、床单与枕套，多种尺寸可选。', '', 1),
(1013, 'P1013', '温和氨基酸洁面乳', '美妆个护', 'ShopMind', '氨基酸表活温和清洁，泡沫细腻，适合日常洁面使用。', '', 1)
ON DUPLICATE KEY UPDATE
    `name` = VALUES(`name`),
    `category` = VALUES(`category`),
    `brand` = VALUES(`brand`),
    `description` = VALUES(`description`),
    `main_image_url` = VALUES(`main_image_url`),
    `status` = VALUES(`status`);

INSERT INTO `sku` (`id`, `product_id`, `sku_no`, `name`, `spec_json`, `price`, `original_price`, `status`) VALUES
(2007, 1005, 'S1005-BR', '茶轴', '{"switch":"茶轴"}', 249.00, 299.00, 1),
(2008, 1005, 'S1005-RD', '红轴', '{"switch":"红轴"}', 269.00, 319.00, 1),
(2009, 1006, 'S1006-BE', '米白', '{"color":"米白"}', 159.00, 199.00, 1),
(2010, 1006, 'S1006-BK', '黑色', '{"color":"黑色"}', 159.00, 199.00, 1),
(2011, 1007, 'S1007-WH-M', '白色 M', '{"color":"白色","size":"M"}', 89.00, 109.00, 1),
(2012, 1007, 'S1007-BK-L', '黑色 L', '{"color":"黑色","size":"L"}', 89.00, 109.00, 1),
(2013, 1008, 'S1008-NV-L', '藏青 L', '{"color":"藏青","size":"L"}', 259.00, 329.00, 1),
(2014, 1008, 'S1008-NV-XL', '藏青 XL', '{"color":"藏青","size":"XL"}', 259.00, 329.00, 1),
(2015, 1009, 'S1009-BL', '深蓝 500ml', '{"color":"深蓝","capacity":"500ml"}', 49.00, 59.00, 1),
(2016, 1009, 'S1009-GY', '浅灰 500ml', '{"color":"浅灰","capacity":"500ml"}', 49.00, 59.00, 1),
(2017, 1010, 'S1010-PP', '紫色', '{"color":"紫色"}', 99.00, 129.00, 1),
(2018, 1010, 'S1010-GY', '灰色', '{"color":"灰色"}', 99.00, 129.00, 1),
(2019, 1011, 'S1011-WH', '白色', '{"color":"白色"}', 139.00, 169.00, 1),
(2020, 1011, 'S1011-WD', '木纹', '{"color":"木纹"}', 149.00, 179.00, 1),
(2021, 1012, 'S1012-BE-15', '1.5m 米白', '{"size":"1.5m","color":"米白"}', 329.00, 399.00, 1),
(2022, 1012, 'S1012-GY-18', '1.8m 浅灰', '{"size":"1.8m","color":"浅灰"}', 359.00, 429.00, 1),
(2023, 1013, 'S1013-100', '100g', '{"spec":"100g"}', 69.00, 89.00, 1)
ON DUPLICATE KEY UPDATE
    `name` = VALUES(`name`),
    `spec_json` = VALUES(`spec_json`),
    `price` = VALUES(`price`),
    `original_price` = VALUES(`original_price`),
    `status` = VALUES(`status`);

INSERT INTO `inventory` (`sku_id`, `total_stock`, `available_stock`, `locked_stock`) VALUES
(2007, 80, 60, 20),
(2008, 30, 0, 30),
(2009, 100, 80, 20),
(2010, 90, 70, 20),
(2011, 120, 100, 20),
(2012, 100, 80, 20),
(2013, 80, 60, 20),
(2014, 20, 5, 15),
(2015, 200, 180, 20),
(2016, 180, 160, 20),
(2017, 90, 70, 20),
(2018, 80, 60, 20),
(2019, 70, 50, 20),
(2020, 60, 40, 20),
(2021, 50, 30, 20),
(2022, 50, 35, 15),
(2023, 150, 130, 20)
ON DUPLICATE KEY UPDATE
    `total_stock` = VALUES(`total_stock`),
    `available_stock` = VALUES(`available_stock`),
    `locked_stock` = VALUES(`locked_stock`);
