class Solution {
    public int missingNumber(int[] nums) {
        Arrays.sort(nums);
        int expected = 0;
        for(int i=0;i<nums.length;i++){
            if(nums[i]!=expected){
                return expected;
            }
            expected++;
        }
        return expected;
    }
}
